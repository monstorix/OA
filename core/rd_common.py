"""串联单公共常量与助手（由原 rundown_views.py 拆出）。

只放排单域的东西：时长归一化、栏目解析、条目快照与拣选辅助。
打印与导出（DOCX / XLSX / HTML / ZIP）在 `core.rd_output`，本模块不依赖输出引擎。
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from django.db.models import Count

from core import rbac
from core.decorators import require_perm
from core.doclist import collaborator_map, tag_map
from core.models import Doc, OAUser, Rundown, RundownCol, RundownItem
from core.siteconfig import site_name
from core import platforms as platform_service
from core.common import prefix_text, to_int

COL_LABELS = {
    "seq": "序号",
    "colname": "栏目",
    "title": "标题",
    "reporter": "记者/编辑",
    "duration": "时长",
    "source": "来源",
    "remark": "备注",
}

EDIT_KEYS = ["colname", "title", "reporter", "duration", "source", "remark"]
DUR_MMSS = re.compile(r"^([0-9]{1,3}):([0-9]{1,2})$")

DUR_MINSEC = re.compile(r"^([0-9]{1,3})分([0-9]{1,2})秒$")

DUR_MIN = re.compile(r"^([0-9]{1,3})分$")

DUR_SEC = re.compile(r"^([0-9]{1,4})秒$")

DUR_NUM = re.compile(r"^[0-9]{1,4}$")

def _editor_area_guard(request):
    """串联单编排/删除类动作：需要 rundown.edit 权限。"""
    return require_perm(request, "rundown.edit")


def _view_guard(request):
    """串联单查看/打印/复制/导出：需要 rundown.use（保存编排组时自动补齐该依赖）。"""
    return require_perm(request, "rundown.use")


def _shift_day(value: date, delta: int) -> date:
    return value + timedelta(days=delta)

def _register_col(name: str | None) -> None:
    value = (name or "").strip()[:50]
    if not value:
        return
    try:
        RundownCol.objects.get_or_create(name=value, defaults={"sortno": 0})
    except Exception:  # noqa: BLE001 —— 栏目字典登记失败不应阻断编排
        pass

def _duration_seconds(raw: str | None) -> int:
    """时长解析：空串视为 0；无法识别返回 -1。"""
    text = (raw or "").strip().replace("：", ":").replace(" ", "").replace("　", "")
    if not text:
        return 0
    match = DUR_MMSS.match(text)
    if match:
        minutes, seconds = int(match.group(1)), int(match.group(2))
        return minutes * 60 + seconds if seconds < 60 else -1
    match = DUR_MINSEC.match(text)
    if match:
        minutes, seconds = int(match.group(1)), int(match.group(2))
        return minutes * 60 + seconds if seconds < 60 else -1
    match = DUR_MIN.match(text)
    if match:
        return int(match.group(1)) * 60
    match = DUR_SEC.match(text)
    if match:
        return int(match.group(1))
    if DUR_NUM.match(text):
        if len(text) <= 2:
            return int(text)
        head, tail = text[:-2], text[-2:]
        if int(tail) < 60:
            return int(head) * 60 + int(tail)
        return int(text)
    return -1

def _duration_norm(raw: str | None) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    seconds = _duration_seconds(text)
    if seconds < 0:
        return text
    return f"{seconds // 60}:{seconds % 60:02d}"

def _duration_human(seconds: int) -> str:
    seconds = max(0, seconds)
    minutes = seconds // 60
    rest = seconds % 60
    if minutes >= 60:
        return f"{minutes // 60} 小时 {minutes % 60} 分"
    return f"{minutes} 分 {rest} 秒"

def _doc_tag_parts_from(tags: list[dict]) -> tuple[str, str]:
    """由标签列表返回 (类型标签名, 专栏标签名顿号串)。"""
    type_name = ""
    columns: list[str] = []
    for tag in tags:
        kind = to_int(tag.get("kind"), 3)
        name = tag.get("name") or ""
        if kind == 2 and not type_name:
            type_name = name
        elif kind != 1:
            columns.append(name)
    return type_name, "、".join(columns)


def _doc_tag_parts(doc_id: int) -> tuple[str, str]:
    """返回 (类型标签名, 专栏标签名顿号串)。"""
    return _doc_tag_parts_from(tag_map([doc_id]).get(doc_id, []))


def _doc_snapshots(doc_ids, title_prefix: str) -> dict[int, dict]:
    """批量生成稿件快照（与 ``_doc_snapshot`` 同口径，避免逐份 N+1 查询）。"""
    ids = sorted({int(value) for value in doc_ids or [] if int(value) > 0})
    if not ids:
        return {}
    docs = list(
        Doc.objects.filter(pk__in=ids, deleted_at__isnull=True).select_related("platform")
    )
    if not docs:
        return {}
    main_map = {doc.id: doc.reporter_id for doc in docs}
    reporters = dict(
        OAUser.objects.filter(
            id__in={doc.reporter_id for doc in docs if doc.reporter_id}
        ).values_list("id", "username")
    )
    coops_map = collaborator_map([doc.id for doc in docs], main_map)
    tags_map = tag_map([doc.id for doc in docs])
    platform_map = (
        platform_service.platform_map()
        if any(doc.platform_id is None for doc in docs)
        else None
    )
    result: dict[int, dict] = {}
    for doc in docs:
        reporter = reporters.get(doc.reporter_id, "") or ""
        coops = list(coops_map.get(doc.id, {}).get("names", []))
        if reporter and coops:
            reporter_display = reporter + "、" + "、".join(coops)
        elif reporter:
            reporter_display = reporter
        else:
            reporter_display = "、".join(coops)
        platform = platform_service.platform_for_doc(doc.platform, platform_map)
        type_tag, col_tags = _doc_tag_parts_from(tags_map.get(doc.id, []))
        prefix = prefix_text(title_prefix, platform["name"], type_tag, col_tags)
        result[doc.id] = {
            "title": prefix + (doc.title or ""),
            "reporter": reporter_display,
            "source": platform["name"],
            "type": platform["code"],
            "platform": platform["code"],
        }
    return result


def _doc_snapshot(doc_id: int, title_prefix: str) -> dict | None:
    return _doc_snapshots([doc_id], title_prefix).get(doc_id)

def _head_text(rd: Rundown) -> str:
    return f"{site_name()} 播出串联单"

def _item_rows(rd: Rundown) -> list[dict]:
    items = list(RundownItem.objects.filter(rundown_id=rd.id).order_by("sortno", "id"))
    rows = []
    for item in items:
        rows.append(
            {
                "id": item.id,
                "sortno": item.sortno,
                "item_type": to_int(item.item_type, 1),
                "doc_id": item.doc_id or 0,
                "colname": item.colname or "",
                "title": item.title or "",
                "reporter": item.reporter or "",
                "duration": item.duration or "",
                "source": item.source or "",
                "remark": item.remark or "",
            }
        )
    return rows

def _item_counts(ids: list[int]) -> dict[int, int]:
    """批量取每份串联单的条目数（RundownItem 无外键，只能按 id 聚合）。"""
    if not ids:
        return {}
    return {
        row["rundown_id"]: row["cnt"]
        for row in RundownItem.objects.filter(rundown_id__in=ids)
        .values("rundown_id")
        .annotate(cnt=Count("id"))
    }


def _duration_sum(rows: list[dict]) -> tuple[int, int]:
    total = 0
    bad = 0
    for row in rows:
        seconds = _duration_seconds(row["duration"])
        if seconds < 0:
            bad += 1
        else:
            total += seconds
    return total, bad

def _col_suggestions() -> list[str]:
    names = list(RundownCol.objects.order_by("sortno", "id").values_list("name", flat=True)[:50])
    seen = set(names)
    for name in Rundown.objects.exclude(colname="").values_list("colname", flat=True).distinct()[:50]:
        text = (name or "").strip()
        if text and text not in seen:
            names.append(text)
            seen.add(text)
    return names

def _parse_export_ids(raw: str | None) -> list[int]:
    seen: set[int] = set()
    for chunk in (raw or "").split(","):
        text = chunk.strip()
        if not text or len(text) > 9 or not text.isdigit():
            continue
        value = int(text)
        if value > 0:
            seen.add(value)
    return sorted(seen)
