"""串联单公共常量与助手（由原 rundown_views.py 拆出）。

只放排单域的东西：时长归一化、栏目解析、模板装载、条目快照与拣选辅助。
打印与导出（DOCX / XLSX / HTML / ZIP）在 `core.rd_output`，本模块不依赖输出引擎。
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from core.decorators import require_perm
from core.doclist import collaborator_map, tag_map
from core.models import Doc, OAUser, Rundown, RundownCol, RundownItem, RundownTpl
from core.siteconfig import site_name
from core.tagconfig import platform_cfg
from core.common import prefix_text, to_int
from core.tpldefault import get_default_id

COL_LABELS = {
    "seq": "序号",
    "colname": "栏目",
    "title": "标题",
    "reporter": "记者/编辑",
    "duration": "时长",
    "source": "来源",
    "remark": "备注",
}

DEFAULT_COLS = "seq,colname,title,reporter,duration,source,remark"

EDIT_KEYS = ["colname", "title", "reporter", "duration", "source", "remark"]

DUR_MMSS = re.compile(r"^([0-9]{1,3}):([0-9]{1,2})$")

DUR_MINSEC = re.compile(r"^([0-9]{1,3})分([0-9]{1,2})秒$")

DUR_MIN = re.compile(r"^([0-9]{1,3})分$")

DUR_SEC = re.compile(r"^([0-9]{1,4})秒$")

DUR_NUM = re.compile(r"^[0-9]{1,4}$")

def _editor_area_guard(request):
    """串联单编排/删除类动作：需要 rundown.edit 权限。"""
    return require_perm(request, "rundown.edit")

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

def _effective_cols(raw: str | None) -> list[str]:
    keys = [item.strip().lower() for item in (raw or "").split(",")]
    keys = [key for key in keys if key in COL_LABELS]
    return keys or DEFAULT_COLS.split(",")

def _template_payload(tpl: RundownTpl | None) -> dict:
    if tpl is None:
        return {
            "id": 0,
            "name": "默认模板",
            "scope": 0,
            "cols": _effective_cols(DEFAULT_COLS),
            "headtext": "{sitename} 播出串联单",
            "signline": "制作,审核",
            "signstyle": 0,
            "paper": 0,
            "defcol": "",
            "titleprefix": "{type}{col}",
            "headprefix": 0,
            "txthead": "",
            "txtitem": "",
        }
    return {
        "id": tpl.id,
        "name": tpl.name or "",
        "scope": to_int(tpl.scope, 0),
        "cols": _effective_cols(tpl.cols),
        "headtext": tpl.headtext or "",
        "signline": tpl.signline or "",
        "signstyle": to_int(tpl.signstyle, 0),
        "paper": 1 if to_int(tpl.paper, 0) == 1 else 0,
        "defcol": tpl.defcol or "",
        "titleprefix": tpl.titleprefix or "",
        "headprefix": to_int(tpl.headprefix, 0),
        "txthead": tpl.txthead or "",
        "txtitem": tpl.txtitem or "",
    }

def _template_for(tpl_id: int) -> dict:
    tpl = RundownTpl.objects.filter(pk=tpl_id).first() if tpl_id > 0 else None
    if tpl is None:
        # 未指定模板 → 用「设为默认」的那套；没有再回退到第一条
        default_id = get_default_id("rundown")
        tpl = RundownTpl.objects.filter(pk=default_id).first() if default_id else None
    if tpl is None:
        tpl = RundownTpl.objects.order_by("id").first()
    return _template_payload(tpl)

def _doc_tag_parts(doc_id: int) -> tuple[str, str]:
    """返回 (类型标签名, 专栏标签名顿号串)。"""
    type_name = ""
    columns: list[str] = []
    for tag in tag_map([doc_id]).get(doc_id, []):
        kind = to_int(tag.get("kind"), 3)
        name = tag.get("name") or ""
        if kind == 2 and not type_name:
            type_name = name
        elif kind != 1:
            columns.append(name)
    return type_name, "、".join(columns)

def _doc_snapshot(doc_id: int, tpl: dict) -> dict | None:
    doc = Doc.objects.filter(pk=doc_id).first()
    if doc is None:
        return None
    reporter = OAUser.objects.filter(pk=doc.Reporter).values_list("username", flat=True).first() or ""
    coops = list(collaborator_map([doc.id]).get(doc.id, {}).get("names", []))

    if reporter and coops:
        reporter_display = reporter + "、" + "、".join(coops)
    elif reporter:
        reporter_display = reporter
    else:
        reporter_display = "、".join(coops)

    doc_type = 1 if to_int(doc.type, 0) == 1 else 0
    platforms = platform_cfg()
    type_tag, col_tags = _doc_tag_parts(doc.id)
    prefix = prefix_text(tpl.get("titleprefix") or "", platforms[doc_type][0], type_tag, col_tags)
    title = prefix + (doc.DocTitle or "")
    return {
        "title": title,
        "reporter": reporter_display,
        "source": "新媒体" if doc_type == 1 else "标准",
        "type": doc_type,
    }

def _head_text(tpl: dict, rd: Rundown) -> str:
    text = tpl.get("headtext") or "{sitename} 播出串联单"
    site = site_name()
    title = rd.title or ""
    if tpl.get("headprefix") == 1:
        title = prefix_text(tpl.get("titleprefix") or "", "", "", rd.colname or "") + title
    return (
        text.replace("{sitename}", site)
        .replace("{date}", rd.rdate.strftime("%Y-%m-%d") if rd.rdate else "")
        .replace("{title}", title)
    )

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
