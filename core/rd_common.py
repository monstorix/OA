"""串联单公共常量与助手（由原 rundown_views.py 拆出）。

时长归一化、栏目解析、模板装载、条目快照、导出排版等都集中在这里，
三个视图模块（rd_list / rd_edit / rd_export）按需导入。
"""

from __future__ import annotations

import io
import logging
import re

from copy import copy
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from django.http import HttpResponse, JsonResponse

from django.utils.html import escape


from core.decorators import require_perm
from core.doclist import collaborator_map, tag_map
from core.docx_template import DocxTemplateError, build_builtin_docx, fill_docx


from core.models import Doc, OAUser, Rundown, RundownCol, RundownItem, RundownTpl
from core.siteconfig import site_name
from core.tagconfig import platform_cfg
from core.template_files import resolve_template_path
from core.template_layout import is_list_rows, row_signature
from core.common import SAFE_FILENAME, prefix_text, to_int
from core.tpldefault import get_default_id

logger = logging.getLogger("oa.templates")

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

TOKEN_RE = re.compile(r"\{[a-z]+\}")

MAX_EXPORT = 50

DEFAULT_BLANK_ROWS = 8

DEFAULT_TXT_HEAD = "{sitename}{colname}（{date}），时长{duration}，节目单如下。"

DEFAULT_TXT_ITEM = "{seq}. {title}"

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

WEEKDAY_NAMES = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]

def rundown_docx_bytes(rd: Rundown, rows: list[dict] | None = None,
                       use_builtin: bool = False,
                       path: Path | None = None) -> bytes | None:
    """用外部 DOCX 模板填充串联单；未上传时按 ``use_builtin`` 回退内置版式。

    ``path`` 可由批量导出传入指定模板；为 None 时读取默认模板。
    """
    if path is None:
        path = resolve_template_path("rundown", "docx")
    if path is None and not use_builtin:
        return None
    rows = _item_rows(rd) if rows is None else rows
    total_seconds, bad = _duration_sum(rows)
    duration = _duration_human(total_seconds)
    if bad:
        duration += "（另有 %d 条待核）" % bad
    date_text = rd.rdate.strftime("%Y-%m-%d") if rd.rdate else ""
    weekday = WEEKDAY_NAMES[rd.rdate.weekday()] if rd.rdate else ""
    header = {
        "{sitename}": site_name(),
        "{date}": date_text,
        "{weekday}": weekday,
        "{title}": rd.title or "",
        "{col}": rd.colname or "",
        "{colname}": rd.colname or "",
        "{totdur}": duration,
        "{count}": str(len(rows)),
        "{creator}": rd.creator_name or "",
        "{generated_at}": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    items = []
    for seq, row in enumerate(rows, start=1):
        items.append({
            "{i_seq}": str(seq),
            "{i_colname}": row["colname"] or rd.colname or "",
            "{i_title}": row["title"] or "",
            "{i_reporter}": row["reporter"] or "",
            "{i_duration}": row["duration"] or "",
            "{i_source}": row["source"] or "",
            "{i_remark}": row["remark"] or "",
            "{i_docid}": ("#%d" % row["doc_id"]) if row["doc_id"] else "",
            "{i_type}": "系统稿件" if row["doc_id"] else "自拟",
        })
    try:
        source = path.read_bytes() if path is not None and path.exists() else build_builtin_docx("rundown")
        return fill_docx(source, header, items)
    except (DocxTemplateError, OSError):
        logger.warning("串联单 DOCX 模板不可用，回退内置 Word 导出", exc_info=True)
        return None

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

def _print_payload(rundown: Rundown, tpl: dict, blank_rows: int):
    rows = _item_rows(rundown)
    full_columns = rundown.colname or ""
    print_rows = []
    for seq, row in enumerate(rows, start=1):
        cells = []
        for key in tpl["cols"]:
            if key == "seq":
                cells.append(str(seq))
            elif key == "colname":
                cells.append(row["colname"] or full_columns)
            else:
                cells.append(row[key])
        print_rows.append({"theme": "", "cells": cells})
    blank_cells = []
    if blank_rows > 0:
        for i in range(blank_rows):
            cells = []
            for key in tpl["cols"]:
                cells.append(str(len(rows) + i + 1) if key == "seq" else "")
            blank_cells.append({"theme": "blank", "cells": cells})
    total_seconds, bad = _duration_sum(rows)
    return rows, print_rows, blank_cells, total_seconds, bad

def _fill_tokens(pattern: str, values: dict[str, str]) -> str:
    """一次性替换模板令牌：不把替换结果再交给后续令牌（避免内容被二次解析）。"""
    return TOKEN_RE.sub(lambda match: values.get(match.group(0), match.group(0)), pattern or "")

def _sign_lines(tpl: dict) -> list[str]:
    return [item.strip() for item in (tpl.get("signline") or "").split(",") if item.strip()]

def _export_table_html(tpl: dict, rows: list[dict], full_col: str, blank_rows: int) -> str:
    columns = tpl["cols"]
    head_cells = "".join(f"<th>{escape(COL_LABELS[key])}</th>" for key in columns)
    body_cells = []
    for seq, row in enumerate(rows, start=1):
        cells = []
        for key in columns:
            if key == "seq":
                cells.append(f'<td class="rd-c-seq">{seq}</td>')
                continue
            value = (row["colname"] or full_col) if key == "colname" else row[key]
            cls = ' class="rd-c-title"' if key == "title" else ""
            cells.append(f"<td{cls}>{escape(value or '')}</td>")
        body_cells.append(f'<tr class="rd-it-tr">{"".join(cells)}</tr>')

    for offset in range(blank_rows):
        cells = []
        for key in columns:
            if key == "seq":
                cells.append(f'<td class="rd-c-seq">{len(rows) + offset + 1}</td>')
            else:
                cells.append("<td>&nbsp;</td>")
        body_cells.append(f"<tr>{''.join(cells)}</tr>")

    if not rows and blank_rows == 0:
        body_cells.append(
            f'<tr><td colspan="{len(columns)}" class="rd-empty">本单暂无条目</td></tr>'
        )

    sign_lines = _sign_lines(tpl)
    inline_sign = to_int(tpl.get("signstyle"), 0) == 1
    if inline_sign and sign_lines:
        if len(columns) >= 3:
            name_span = len(columns) - 2
            for name in sign_lines:
                body_cells.append(
                    f'<tr class="rd-sign-tr"><td colspan="{name_span}" class="rd-sign-name">'
                    f'{escape(name)}</td><td class="rd-sign-box">签字</td>'
                    f'<td class="rd-sign-box">日期</td></tr>'
                )
        elif columns:
            for name in sign_lines:
                body_cells.append(
                    f'<tr class="rd-sign-tr"><td colspan="{len(columns)}" class="rd-sign-name">'
                    f'{escape(name)}　签字：＿＿＿＿＿　日期：＿＿＿＿＿</td></tr>'
                )

    html = (
        f'<table class="rd-table"><thead><tr>{head_cells}</tr></thead>'
        f'<tbody>{"".join(body_cells)}</tbody></table>'
    )
    if sign_lines and not inline_sign:
        html += (
            '<div class="rd-sign">'
            + "".join(
                f'<span class="rd-sign-item">{escape(name)}：'
                f'<span class="rd-sign-line"></span></span>'
                for name in sign_lines
            )
            + "</div>"
        )
    return html

def _export_body_html(tpl: dict, rd: Rundown, rows: list[dict], blank_rows: int) -> str:
    subline = "播出日期：" + (rd.rdate.strftime("%Y-%m-%d") if rd.rdate else "")
    if "duration" in tpl["cols"]:
        total_seconds, bad = _duration_sum(rows)
        subline += "　总时长：" + _duration_human(total_seconds)
        if bad:
            subline += f"（另有 {bad} 条时长待核）"
    return (
        f'<h1 class="rd-head">{escape(_head_text(tpl, rd))}</h1>'
        f'<p class="rd-subline">{escape(subline)}</p>'
        + _export_table_html(tpl, rows, rd.colname or "", blank_rows)
    )

def _text_export(tpl: dict, rd: Rundown, rows: list[dict]) -> str:
    """模板 txthead/txtitem 令牌合成纯文本；空令牌模式采用内置默认。"""
    head_pattern = (tpl.get("txthead") or "").strip() or DEFAULT_TXT_HEAD
    item_pattern = (tpl.get("txtitem") or "").strip() or DEFAULT_TXT_ITEM
    total_seconds, bad = _duration_sum(rows)
    duration = _duration_human(total_seconds)
    if bad:
        duration += f"（另有 {bad} 条待核）"
    full_col = rd.colname or ""
    head = _fill_tokens(
        head_pattern,
        {
            "{sitename}": site_name(),
            "{colname}": full_col,
            "{date}": rd.rdate.strftime("%Y-%m-%d") if rd.rdate else "",
            "{duration}": duration,
            "{title}": rd.title or "",
        },
    )
    lines = []
    for seq, row in enumerate(rows, start=1):
        lines.append(
            _fill_tokens(
                item_pattern,
                {
                    "{seq}": str(seq),
                    "{title}": row["title"] or "",
                    "{colname}": row["colname"] or full_col,
                    "{dur}": row["duration"] or "",
                    "{remark}": row["remark"] or "",
                },
            )
        )
    return head + "".join("\r\n" + line for line in lines)

def _export_entry_name(rd: Rundown, ext: str) -> str:
    base = (
        f"{rd.rdate.strftime('%Y-%m-%d')}_{rd.title or ''}"
        if rd.rdate
        else (rd.title or "串联单")
    )
    safe = SAFE_FILENAME.sub("_", base).strip("_") or "串联单"
    return f"{safe}({rd.id}).{ext}"

def _export_error(message: str) -> JsonResponse:
    return JsonResponse(
        {"ok": False, "msg": message},
        status=400,
        json_dumps_params={"ensure_ascii": False},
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

def _xlsx_template_path() -> Path | None:
    return resolve_template_path("rundown", "xlsx")

def _item_token_values(item: dict, seq: int, full_col: str) -> dict[str, str]:
    return {
        "{i_seq}": str(seq),
        "{i_colname}": item["colname"] or full_col,
        "{i_title}": item["title"],
        "{i_reporter}": item["reporter"],
        "{i_duration}": item["duration"],
        "{i_source}": item["source"],
        "{i_remark}": item["remark"],
    }

def _fill_xlsx_template(rundown: Rundown, tpl: dict) -> bytes:
    """按 {i_*} 条目块克隆填充上传的 XLSX 模板，保留样式/行高/合并单元格。"""
    from openpyxl import load_workbook

    rows = _item_rows(rundown)
    total_seconds, _bad = _duration_sum(rows)
    full_col = rundown.colname or ""
    header_values = {
        "{sitename}": site_name(),
        "{date}": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
        "{title}": rundown.title or "",
        "{col}": full_col,
        "{totdur}": _duration_human(total_seconds) if "duration" in tpl["cols"] else "",
    }
    item_values = [_item_token_values(row, index + 1, full_col) for index, row in enumerate(rows)]
    if not item_values:
        item_values = [_item_token_values(
            {"colname": "", "title": "", "reporter": "", "duration": "", "source": "", "remark": ""},
            1,
            full_col,
        )]

    workbook = load_workbook(_xlsx_template_path())
    for sheet in workbook.worksheets:
        max_row = sheet.max_row
        max_col = sheet.max_column
        block_rows = []
        for row_index in range(1, max_row + 1):
            if any(
                isinstance(sheet.cell(row=row_index, column=col_index).value, str)
                and "{i_" in sheet.cell(row=row_index, column=col_index).value
                for col_index in range(1, max_col + 1)
            ):
                block_rows.append(row_index)
        block_start = min(block_rows) if block_rows else 0
        block_end = max(block_rows) if block_rows else 0
        block_h = block_end - block_start + 1 if block_rows else 0
        item_count = len(item_values)

        def _signature(row_index: int) -> tuple:
            # 只比令牌排布，不比令牌周围的固定文字，避免行号等模板文字造成误判。
            return row_signature(
                (col_index, re.findall(r"\{i_[A-Za-z0-9_]+\}", value))
                for col_index in range(1, max_col + 1)
                for value in [sheet.cell(row=row_index, column=col_index).value]
                if isinstance(value, str) and "{i_" in value
            )

        # 列表式模板：预留多行且每行令牌排布完全相同 → 每行一篇，
        # 不能把整段预留行当作一篇的版式再复制。
        list_like = bool(block_rows) and is_list_rows(
            list(range(block_start, block_end + 1)), _signature
        )

        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    for key, replacement in header_values.items():
                        cell.value = cell.value.replace(key, replacement)

        if not block_rows:
            continue

        style_rows = []
        for offset in range(block_h):
            source_row = block_start + offset
            cells = {}
            for col_index in range(1, max_col + 1):
                source = sheet.cell(row=source_row, column=col_index)
                cells[col_index] = {
                    "value": source.value,
                    "style": {
                        "font": copy(source.font) if source.has_style else None,
                        "fill": copy(source.fill) if source.has_style else None,
                        "border": copy(source.border) if source.has_style else None,
                        "alignment": copy(source.alignment) if source.has_style else None,
                        "protection": copy(source.protection) if source.has_style else None,
                        "number_format": source.number_format,
                    }
                }
            style_rows.append({"height": sheet.row_dimensions[source_row].height, "cells": cells})
        block_merges = [
            m for m in sheet.merged_cells.ranges
            if m.min_row >= block_start and m.max_row <= block_end
        ]
        below_merges = [m for m in sheet.merged_cells.ranges if m.min_row > block_end]
        row_merges = [
            m for m in block_merges
            if m.min_row == block_start and m.max_row == block_start
        ]
        blank = {}
        for row_index in range(block_start, block_end + 1):
            for col_index in range(1, max_col + 1):
                value = sheet.cell(row=row_index, column=col_index).value
                if isinstance(value, str):
                    for token in re.findall(r"\{i_[A-Za-z0-9_]+\}", value):
                        blank[token] = ""
        below_heights = {
            row_index: sheet.row_dimensions[row_index].height
            for row_index in range(block_end + 1, max_row + 1)
            if sheet.row_dimensions[row_index].height is not None
        }

        unit_h = 1 if list_like else block_h
        units = max(item_count, block_h) if list_like else item_count
        delta = units * unit_h - block_h
        if delta > 0:
            sheet.insert_rows(block_end + 1, delta)
            for row_index, height in below_heights.items():
                sheet.row_dimensions[row_index + delta].height = height
            current = {str(m): m for m in sheet.merged_cells.ranges}
            for merged in below_merges:
                shifted = (
                    merged.min_col, merged.min_row + delta,
                    merged.max_col, merged.max_row + delta,
                )
                shifted_str = f"{sheet.cell(row=shifted[1], column=shifted[0]).coordinate}:{sheet.cell(row=shifted[3], column=shifted[2]).coordinate}"
                if shifted_str not in current:
                    try:
                        sheet.merged_cells.ranges.remove(merged)
                    except (KeyError, ValueError):
                        pass
                    sheet.merge_cells(
                        start_row=merged.min_row + delta, start_column=merged.min_col,
                        end_row=merged.max_row + delta, end_column=merged.max_col,
                    )

        for unit in range(units):
            values = item_values[unit] if unit < item_count else blank
            for offset in range(unit_h):
                target_row = block_start + unit * unit_h + offset
                if target_row != block_start + offset:
                    if style_rows[offset]["height"] is not None:
                        sheet.row_dimensions[target_row].height = style_rows[offset]["height"]
                    for col_index, info in style_rows[offset]["cells"].items():
                        style = info["style"]
                        target = sheet.cell(row=target_row, column=col_index)
                        target.value = info["value"]
                        if style["font"] is not None:
                            target.font = copy(style["font"])
                            target.fill = copy(style["fill"])
                            target.border = copy(style["border"])
                            target.alignment = copy(style["alignment"])
                            target.protection = copy(style["protection"])
                        target.number_format = style["number_format"]
                    if list_like:
                        # 只有新插入的行需要补横向合并；原有预留行已带版式。
                        if target_row > block_end:
                            for merged in row_merges:
                                try:
                                    sheet.merge_cells(
                                        start_row=target_row, start_column=merged.min_col,
                                        end_row=target_row, end_column=merged.max_col,
                                    )
                                except ValueError:
                                    pass
                    else:
                        for merged in block_merges:
                            sheet.merge_cells(
                                start_row=merged.min_row + unit * unit_h,
                                start_column=merged.min_col,
                                end_row=merged.max_row + unit * unit_h,
                                end_column=merged.max_col,
                            )
                for col_index in range(1, max_col + 1):
                    cell = sheet.cell(row=target_row, column=col_index)
                    if isinstance(cell.value, str) and "{i_" in cell.value:
                        text = cell.value
                        for key, replacement in values.items():
                            text = text.replace(key, replacement)
                        cell.value = text

    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()

def _xlsx_download(rundown: Rundown, data: bytes) -> HttpResponse:
    filename = f"串联单_{rundown.rdate.strftime('%Y-%m-%d') if rundown.rdate else ''}_{rundown.title or ''}.xlsx"
    filename = SAFE_FILENAME.sub("_", filename).strip("_") or "串联单.xlsx"
    response = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = (
        f"attachment; filename=\"rundown.xlsx\"; filename*=UTF-8''{quote(filename)}"
    )
    return response

def _xlsx_response(rundown: Rundown, tpl: dict) -> HttpResponse:
    path = _xlsx_template_path()
    if path is not None and path.exists():
        try:
            return _xlsx_download(rundown, _fill_xlsx_template(rundown, tpl))
        except Exception:  # noqa: BLE001 —— 模板损坏时回退内置版式
            pass
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    rows = _item_rows(rundown)
    total_seconds, _bad = _duration_sum(rows)
    columns = tpl["cols"]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "串联单"
    ncols = max(1, len(columns))
    last_col = get_column_letter(ncols)

    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    sheet.merge_cells(f"A1:{last_col}1")
    sheet["A1"] = _head_text(tpl, rundown)
    sheet["A1"].font = Font(name="宋体", size=15, bold=True)
    sheet["A1"].alignment = center
    sheet["A1"].border = border

    subline = f"播出日期：{rundown.rdate.strftime('%Y-%m-%d') if rundown.rdate else ''}"
    if "duration" in columns:
        subline += f"　总时长：{_duration_human(total_seconds)}"
    sheet.merge_cells(f"A2:{last_col}2")
    sheet["A2"] = subline
    sheet["A2"].font = Font(name="宋体", size=11)
    sheet["A2"].alignment = left
    sheet["A2"].border = border

    header_row = 3
    header_fill = PatternFill("solid", fgColor="EEEEEE")
    for index, key in enumerate(columns, start=1):
        cell = sheet.cell(row=header_row, column=index, value=COL_LABELS[key])
        cell.font = Font(name="宋体", size=11, bold=True)
        cell.alignment = center
        cell.border = border
        cell.fill = header_fill

    widths = {"seq": 6, "colname": 16, "title": 42, "reporter": 18, "duration": 10, "source": 12, "remark": 24}
    for index, key in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = widths.get(key, 14)

    full_col = rundown.colname or ""
    for row_index, row in enumerate(rows, start=header_row + 1):
        for col_index, key in enumerate(columns, start=1):
            if key == "seq":
                value = row_index - header_row
            elif key == "colname":
                value = row["colname"] or full_col
            else:
                value = row[key]
            cell = sheet.cell(row=row_index, column=col_index, value=value)
            cell.font = Font(name="宋体", size=11)
            cell.border = border
            cell.alignment = center if key in ("seq", "duration") else left

    if tpl["signline"]:
        sign_row = header_row + len(rows) + 1
        sheet.merge_cells(start_row=sign_row, start_column=1, end_row=sign_row, end_column=ncols)
        sheet.cell(row=sign_row, column=1, value="　　".join(f"{s}：________" for s in tpl["signline"].split(",") if s.strip()))
        sheet.cell(row=sign_row, column=1).border = border
        sheet.cell(row=sign_row, column=1).alignment = left

    sheet.freeze_panes = f"A{header_row + 1}"
    sheet.print_title_rows = f"{header_row}:{header_row}"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.orientation = "portrait" if tpl["paper"] == 1 else "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_margins.left = 0.4
    sheet.page_margins.right = 0.4
    sheet.page_margins.top = 0.5
    sheet.page_margins.bottom = 0.5

    stream = io.BytesIO()
    workbook.save(stream)
    data = stream.getvalue()

    return _xlsx_download(rundown, data)
