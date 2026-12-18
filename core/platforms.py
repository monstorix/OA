"""平台标签服务：稳定字符串编码 + ``legacy_type`` 整数映射。

- 平台身份统一用 ``code``（小写字母/数字/下划线），主键即编码，创建后不可改；
- 稿件通过 ``Doc.platform`` 外键（物理列 ``type``）指向 ``Platform.legacy_type``，
  新增平台自动取下一个整数；
- 平台名、配色、图标、排序、启用、默认、计分与输出标签（{doctype}）都在
  平台表维护；表格缺失（尚未迁移）时回退内置两项，避免阻断启动。
"""

from __future__ import annotations

import re

from django.db import DatabaseError, transaction
from django.db.models import Count, Q

DEFAULT_CODE = "standard"
_BUILTIN = (
    {
        "code": "standard",
        "name": "标准",
        "color": "#D6EAF8",
        "icon": "bi-tv",
        "sortno": 0,
        "enabled": True,
        "is_default": True,
        "legacy_type": 0,
        "doctype_label": "标准稿件",
        "scorable": True,
    },
    {
        "code": "newmedia",
        "name": "新媒",
        "color": "#FCF3CF",
        "icon": "bi-phone",
        "sortno": 1,
        "enabled": True,
        "is_default": False,
        "legacy_type": 1,
        "doctype_label": "新媒体稿件",
        "scorable": False,
    },
)

_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_ICON_RE = re.compile(r"^bi-[a-z0-9-]{1,39}$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{1,6}$")

# 平台管理页可选的图标（值 -> 中文名）
ICON_OPTIONS = (
    ("bi-tv", "电视"),
    ("bi-phone", "手机"),
    ("bi-globe", "网站"),
    ("bi-broadcast", "广播"),
    ("bi-newspaper", "报刊"),
    ("bi-camera-video", "视频"),
    ("bi-megaphone", "新媒体"),
)


def _builtin_rows() -> list[dict]:
    return [dict(item) for item in _BUILTIN]


def _normalize_rows(rows: list[dict]) -> list[dict]:
    rows = sorted(
        rows,
        key=lambda item: (
            int(item.get("sortno") or 0),
            int(item.get("legacy_type") or 0),
            str(item.get("code") or ""),
        ),
    )
    return rows


def all_platforms() -> list[dict]:
    """全部平台（含停用），每次从库里读取最新快照。"""
    from core.models import Platform

    try:
        rows = list(
            Platform.objects.values(
                "code", "name", "color", "icon", "sortno", "enabled",
                "is_default", "legacy_type", "doctype_label", "scorable",
            )
        )
    except DatabaseError:
        return _builtin_rows()
    return _normalize_rows(rows) if rows else _builtin_rows()


def active_platforms() -> list[dict]:
    return [item for item in all_platforms() if item.get("enabled")]


def platform_map() -> dict[str, dict]:
    return {item["code"]: item for item in all_platforms()}


def by_legacy(legacy_type) -> dict | None:
    try:
        value = int(legacy_type)
    except (TypeError, ValueError):
        return None
    for item in all_platforms():
        if int(item["legacy_type"]) == value:
            return item
    return None


def default_platform() -> dict:
    rows = all_platforms()
    for item in rows:
        if item.get("is_default") and item.get("enabled"):
            return item
    for item in rows:
        if item["code"] == DEFAULT_CODE:
            return item
    for item in rows:
        if item.get("enabled"):
            return item
    return rows[0]


def default_code() -> str:
    return default_platform()["code"]


def default_legacy_type() -> int:
    return int(default_platform()["legacy_type"])


def platform_for_doc(doc_type) -> dict:
    """按稿件平台外键值（``doc.platform_id``，历史整数）找平台；找不到回退默认平台。"""
    found = by_legacy(doc_type if doc_type is not None else 0)
    return found or default_platform()


def resolve_platform(raw) -> dict | None:
    """解析平台编码或历史整数平台取值；空值/未知返回 None。"""
    if raw is None:
        return None
    if isinstance(raw, dict):
        raw = raw.get("code") or raw.get("value")
    text = str(raw).strip()
    if not text:
        return None
    rows = all_platforms()
    for item in rows:
        if item["code"] == text:
            return item
    try:
        number = int(text)
    except (TypeError, ValueError):
        return None
    for item in rows:
        if int(item["legacy_type"]) == number:
            return item
    return None


def doctype_label(platform: dict | None) -> str:
    if not platform:
        return ""
    text = (platform.get("doctype_label") or "").strip()
    if text:
        return text
    return "%s稿件" % (platform.get("name") or "")


def choices(*, include_disabled: bool = False, current_code: str = "") -> list[dict]:
    """下拉/单选选项；当前值即使已停用也保留，避免编辑时丢失显示。"""
    result = []
    for item in all_platforms():
        if not include_disabled and not item.get("enabled") and item["code"] != current_code:
            continue
        result.append({
            "code": item["code"],
            "key": item["code"],
            "value": int(item["legacy_type"]),
            "label": item["name"],
            "name": item["name"],
            "color": item["color"],
            "icon": item["icon"],
            "doctype_label": doctype_label(item),
            "scorable": bool(item.get("scorable")),
            "enabled": bool(item.get("enabled")),
            "is_default": bool(item.get("is_default")),
        })
    return result


def legacy_cfg() -> dict[int, tuple[str, str]]:
    """旧调用口径：``legacy_type -> (显示名, 配色)``。"""
    return {
        int(item["legacy_type"]): (item.get("name") or item["code"], item.get("color") or "#E5ECF9")
        for item in all_platforms()
    }


def scorable_platforms() -> list[dict]:
    return [item for item in all_platforms() if item.get("scorable")]


def scorable_legacy_types() -> list[int]:
    return [int(item["legacy_type"]) for item in scorable_platforms()]


def scorable_q() -> Q:
    """可计分稿件的查询条件（历史空类型按 0 处理）。"""
    values = scorable_legacy_types()
    if not values:
        return Q(pk__in=[])
    condition = Q(platform_id__in=values)
    if 0 in values:
        condition |= Q(platform__isnull=True)
    return condition


def doc_filter(platform: dict) -> Q:
    """某平台稿件条件；legacy_type=0 时把历史空类型一并算入。"""
    legacy = int(platform["legacy_type"])
    condition = Q(platform_id=legacy)
    if legacy == 0:
        condition |= Q(platform__isnull=True)
    return condition


def usage_counts() -> dict[str, int]:
    """按平台统计稿件数（含回收站），空类型归入 legacy_type=0 的平台。"""
    from core.models import Doc

    grouped = {
        row["platform_id"]: int(row["count"])
        for row in Doc.objects.values("platform_id").annotate(count=Count("id"))
    }
    null_count = int(grouped.pop(None, 0))
    result: dict[str, int] = {}
    for item in all_platforms():
        count = grouped.get(int(item["legacy_type"]), 0)
        if int(item["legacy_type"]) == 0:
            count += null_count
        result[item["code"]] = count
    return result


def normalize_code(raw) -> str:
    code = str(raw or "").strip().lower()
    if not _CODE_RE.match(code):
        raise ValueError("平台编码需为小写字母开头，由字母、数字、下划线组成（2–32 位）")
    return code


def _color(raw) -> str:
    value = str(raw or "").strip()
    return value if _COLOR_RE.match(value) else "#E5ECF9"


def _icon(raw) -> str:
    value = str(raw or "").strip()
    return value if _ICON_RE.match(value) else "bi-tv"


def _int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _bool(raw) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip() in ("1", "on", "true", "True")


def _clean_name(raw) -> str:
    name = str(raw or "").strip()[:20]
    if not name:
        raise ValueError("平台名称不能为空")
    return name


def _clean_doctype(raw, name: str) -> str:
    text = str(raw or "").strip()[:30]
    return text or ("%s稿件" % name)


def create_platform(data: dict) -> dict:
    from core.models import Platform

    code = normalize_code(data.get("code"))
    name = _clean_name(data.get("name"))
    is_default = _bool(data.get("is_default"))
    enabled = True if is_default else _bool(data.get("enabled", True))
    with transaction.atomic():
        if Platform.objects.filter(pk=code).exists():
            raise ValueError("平台编码已存在，请更换编码")
        used = list(Platform.objects.select_for_update().values_list("legacy_type", flat=True))
        legacy_type = (max(used) + 1) if used else 0
        if is_default:
            Platform.objects.filter(is_default=True).update(is_default=False)
        Platform.objects.create(
            code=code,
            name=name,
            color=_color(data.get("color")),
            icon=_icon(data.get("icon")),
            sortno=_int(data.get("sortno"), 0),
            enabled=enabled,
            is_default=is_default,
            legacy_type=legacy_type,
            doctype_label=_clean_doctype(data.get("doctype_label"), name),
            scorable=_bool(data.get("scorable")),
        )
    return platform_map()[code]


def update_platform(code: str, data: dict) -> dict:
    from core.models import Platform

    with transaction.atomic():
        row = Platform.objects.select_for_update().filter(pk=code).first()
        if row is None:
            raise ValueError("平台不存在")
        name = _clean_name(data.get("name"))
        is_default = _bool(data.get("is_default"))
        enabled = _bool(data.get("enabled"))
        if row.is_default and not enabled:
            raise ValueError("默认平台不能停用，请先将其他平台设为默认")
        if is_default and not enabled:
            raise ValueError("默认平台需保持启用")
        if row.is_default and not is_default:
            other_default = (
                Platform.objects.filter(is_default=True)
                .exclude(pk=code)
                .exists()
            )
            if not other_default:
                raise ValueError("至少保留一个默认平台")
        if is_default and not row.is_default:
            Platform.objects.filter(is_default=True).exclude(pk=code).update(is_default=False)
        Platform.objects.filter(pk=code).update(
            name=name,
            color=_color(data.get("color")),
            icon=_icon(data.get("icon")),
            sortno=_int(data.get("sortno"), 0),
            enabled=enabled,
            is_default=is_default,
            doctype_label=_clean_doctype(data.get("doctype_label"), name),
            scorable=_bool(data.get("scorable")),
        )
    return platform_map()[code]


def delete_platform(code: str) -> None:
    from core.models import Platform

    platform = platform_map().get(code)
    if platform is None:
        raise ValueError("平台不存在")
    if platform.get("is_default"):
        raise ValueError("默认平台不能删除，请先指定其他默认平台")
    from core.models import Doc

    count = Doc.objects.filter(doc_filter(platform)).count()
    if count > 0:
        raise ValueError(
            "该平台还有 %d 篇稿件，不能直接删除；请先停用或迁移到其他平台" % count
        )
    Platform.objects.filter(pk=code).delete()


def migrate_platform(code: str, target_code: str) -> int:
    """把来源平台全部稿件迁到目标平台，随后删除来源平台及其归类规则。"""
    from core.models import Doc, Platform

    source = platform_map().get(code)
    if source is None:
        raise ValueError("平台不存在")
    if source.get("is_default"):
        raise ValueError("默认平台不能迁移删除，请先指定其他默认平台")
    target = platform_map().get(str(target_code or "").strip())
    if target is None:
        raise ValueError("目标平台不存在")
    if source["code"] == target["code"]:
        raise ValueError("请选择其他平台作为迁移目标")
    if not target.get("enabled"):
        raise ValueError("目标平台已停用，请先启用")
    with transaction.atomic():
        count = int(
            Doc.objects.filter(doc_filter(source)).update(
                platform_id=int(target["legacy_type"])
            )
        )
        Platform.objects.filter(pk=code).delete()
    return count
