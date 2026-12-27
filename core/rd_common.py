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

# 编单主表只保留节目编排字段；来源/备注是打印与手抄补充，走「打印补充」独立弹窗维护
EDIT_KEYS = ["colname", "title", "reporter", "duration"]
PRINT_EXTRA_KEYS = ["source", "remark"]

RUNDOWN_STATUS_OPTIONS = [
    (0, "草稿", "secondary", "bi-pencil"),
    (1, "编排中", "info", "bi-list-check"),
    (2, "已定稿", "success", "bi-check-lg"),
    (3, "已播", "primary", "bi-broadcast"),
    (4, "归档", "secondary", "bi-archive"),
]
RUNDOWN_STATUS_KEYS = {
    0: "draft", 1: "editing", 2: "finalized", 3: "broadcast", 4: "archived",
}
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
    """由标签列表返回 (类型标签名, 栏目标签名顿号串)。

    新口径：kind=4「栏目」优先；没有栏目标签时回退 kind=3「专栏」，
    以兼容只挂了短期专栏标签的历史稿件。
    """
    type_name = ""
    columns: list[str] = []
    specials: list[str] = []
    for tag in tags:
        kind = to_int(tag.get("kind"), 3)
        name = tag.get("name") or ""
        if kind == 2 and not type_name:
            type_name = name
        elif kind == 4 and name:
            columns.append(name)
        elif kind == 3 and name:
            specials.append(name)
    return type_name, "、".join(columns or specials)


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
        raw_title = doc.title or ""
        result[doc.id] = {
            "title": prefix + raw_title,
            "raw_title": raw_title,
            "prefix": prefix,
            "reporter": reporter_display,
            "source": platform["name"],
            "platform": platform["code"],
            "platform_name": platform["name"],
            "type_tag": type_tag,
            "ver": doc.row_ver,
            "status": to_int(doc.status, 0),
        }
    return result


def item_title_prefix(pattern: str, snapshot: dict | None, column_name: str) -> str:
    """按条目有效栏目（主栏目）生成打印前缀，不再取稿件分类栏目。

    平台/类型仍来自稿件；自拟条目只有栏目（无平台/类型）。
    """
    if not snapshot:
        return prefix_text(pattern, "", "", column_name or "")
    return prefix_text(
        pattern,
        snapshot.get("platform_name") or snapshot.get("source") or "",
        snapshot.get("type_tag") or "",
        column_name or "",
    )


def resolve_item_column(rundown, item) -> str:
    """单条目主栏目：条目栏目优先，其次整单默认栏目；都没有返回空串。"""
    col = (getattr(item, "colname", "") or "").strip()
    if col:
        return col
    return (getattr(rundown, "colname", "") or "").strip()


def _doc_live_map(doc_ids) -> dict[int, dict]:
    """批量读取稿件当前信息（含回收站/已删除），供编排页变更检测与同步使用。"""
    ids = sorted({int(value) for value in doc_ids or [] if int(value) > 0})
    if not ids:
        return {}
    docs = list(Doc.objects.filter(pk__in=ids).select_related("platform"))
    if not docs:
        return {}
    main_map = {doc.id: doc.reporter_id for doc in docs}
    reporters = dict(
        OAUser.objects.filter(
            id__in={doc.reporter_id for doc in docs if doc.reporter_id}
        ).values_list("id", "username")
    )
    coops_map = collaborator_map([doc.id for doc in docs], main_map)
    platform_map = (
        platform_service.platform_map()
        if any(doc.platform_id is None for doc in docs)
        else None
    )
    from core import review as review_service

    review_snapshot = review_service.load_snapshot()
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
        state = review_service.basic_state(doc, review_snapshot)
        result[doc.id] = {
            "title": doc.title or "",
            "reporter": reporter_display,
            "source": platform["name"],
            "status": to_int(doc.status, 0),
            "status_text": state["status_text"],
            "review_stale": bool(state.get("stale")),
            "ver": doc.row_ver,
            "deleted": doc.deleted_at is not None,
        }
    return result


def _doc_snapshot(doc_id: int, title_prefix: str) -> dict | None:
    return _doc_snapshots([doc_id], title_prefix).get(doc_id)

def _head_text(rd: Rundown) -> str:
    return f"{site_name()} 播出串联单"

def _item_rows(rd: Rundown) -> list[dict]:
    from core import columns as column_service

    items = list(RundownItem.objects.filter(rundown_id=rd.id).order_by("sortno", "id"))
    col_map = column_service.item_column_map([item.id for item in items])
    rows = []
    for item in items:
        entry = col_map.get(item.id) or {}
        raw_primary = (entry.get("primary") or item.colname or "").strip()
        # 主栏目为空时回退整单默认栏目（物化前的历史数据 / 未设栏目条目）
        primary = raw_primary or (rd.colname or "").strip()
        columns = list(entry.get("columns") or ([raw_primary] if raw_primary else []))
        if primary and primary not in columns:
            columns = [primary] + columns
        rows.append(
            {
                "id": item.id,
                "sortno": item.sortno,
                "item_type": to_int(item.item_type, 1),
                "doc_id": item.doc_id or 0,
                "colname": primary,
                "colnames": columns,
                "columns_csv": "、".join(columns),
                "replay_of_id": item.replay_of_id or 0,
                "title": item.title or "",
                "reporter": item.reporter or "",
                "duration": item.duration or "",
                "planned_duration_seconds": item.planned_duration_seconds,
                "source": item.source or "",
                "remark": item.remark or "",
                "doc_title_snapshot": item.doc_title_snapshot or "",
                "doc_reporter_snapshot": item.doc_reporter_snapshot or "",
                "doc_source_snapshot": item.doc_source_snapshot or "",
                "doc_ver_snapshot": item.doc_ver_snapshot,
                "doc_status_snapshot": item.doc_status_snapshot,
                "updated_at": item.updated_at.strftime("%Y-%m-%d %H:%M:%S")
                if item.updated_at
                else "",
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
        planned = row.get("planned_duration_seconds")
        if planned is not None:
            total += max(0, int(planned))
            continue
        seconds = _duration_seconds(row.get("duration"))
        if seconds < 0:
            bad += 1
        else:
            total += seconds
    return total, bad

def _col_suggestions() -> list[str]:
    """编排页栏目选项只来自启用中的栏目主数据，避免历史手输值/停用栏目污染。"""
    return list(
        RundownCol.objects.filter(enabled=True)
        .order_by("sortno", "id").values_list("name", flat=True)[:200]
    )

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
