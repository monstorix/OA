"""串联单输出：打印页、Word / 文本 / ZIP 批量导出、PDF 与 XLSX。

与排单（rd_list / rd_edit）解耦：排单只依赖 `core.rd_common` 的域数据；
本模块才依赖 DOCX / XLSX 填充、PDF 转换与归档等公共输出能力。
"""

from __future__ import annotations

import io
import logging
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.html import escape

from core import office_pdf
from core.common import SAFE_FILENAME, parse_date, to_int
from core.decorators import role_required
from core.docx_export import html_to_docx
from core.http_utils import attachment_response, clean_filename, inline_pdf_response
from core.formtypes import source_kinds, type_name_map
from core.models import Rundown, RundownTpl
from core.output import assemble
from core.output.docx import DocxTemplateError, build_builtin_docx
from core.output.packaging import ArchiveEntry, zip_entries
from core.output.pipeline import render_docx, render_xlsx_table
from core.output.print_options import (
    build_print_choices,
    effective_file_row,
    select_print_choice,
)
from core.output.sources import Source
from core.output.templates import (
    RESERVE_KEEP,
    norm_reserve_policy,
    output_templates_for,
    output_tpl_path,
    resolve_template_info_for,
    template_path,
)
from core.rd_common import (
    COL_LABELS,
    _duration_human,
    _duration_sum,
    _editor_area_guard,
    _head_text,
    _item_rows,
    _parse_export_ids,
    _template_for,
)
from core.siteconfig import site_name

logger = logging.getLogger("oa.templates")

MAX_EXPORT = 50

DEFAULT_BLANK_ROWS = 8

DEFAULT_TXT_HEAD = "{sitename}{colname}（{date}），时长{duration}，节目单如下。"

DEFAULT_TXT_ITEM = "{seq}. {title}"

TOKEN_RE = re.compile(r"\{[a-z]+\}")

WEEKDAY_NAMES = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def rundown_docx_bytes(rd: Rundown, rows: list[dict] | None = None,
                       use_builtin: bool = False,
                       path: Path | None = None,
                       reserve_policy: str = RESERVE_KEEP) -> bytes | None:
    """用外部 DOCX 模板填充串联单；未上传时按 ``use_builtin`` 回退内置版式。

    ``path`` 可由批量导出传入指定模板；为 None 时读取默认模板与预留行策略。
    """
    if path is None:
        path, reserve_policy = resolve_template_info_for(source_kinds("rundown"), "docx")
    reserve_policy = norm_reserve_policy(reserve_policy)
    if path is None and not use_builtin:
        return None
    rows = _item_rows(rd) if rows is None else rows
    total_seconds, bad = _duration_sum(rows)
    duration = _duration_human(total_seconds)
    if bad:
        duration += "（另有 %d 条待核）" % bad
    date_text = rd.rdate.strftime("%Y-%m-%d") if rd.rdate else ""
    weekday = WEEKDAY_NAMES[rd.rdate.weekday()] if rd.rdate else ""
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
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
        "{generated_at}": generated,
    }
    header.update({
        "{rd_sitename}": header["{sitename}"],
        "{rd_date}": date_text,
        "{rd_weekday}": weekday,
        "{rd_title}": header["{title}"],
        "{rd_col}": header["{col}"],
        "{rd_colname}": header["{colname}"],
        "{rd_totdur}": duration,
        "{rd_count}": header["{count}"],
        "{rd_creator}": header["{creator}"],
        "{rd_generated_at}": generated,
    })
    doc_ids = [row["doc_id"] for row in rows if row["doc_id"]]
    header.update(assemble.linked_doc_summary(doc_ids))
    doc_metas = assemble.doc_meta_map(doc_ids)
    empty_doc_item = assemble.doc_item_tokens({})
    items = []
    for seq, row in enumerate(rows, start=1):
        item = {
            "{i_seq}": str(seq),
            "{i_colname}": row["colname"] or rd.colname or "",
            "{i_title}": row["title"] or "",
            "{i_reporter}": row["reporter"] or "",
            "{i_duration}": row["duration"] or "",
            "{i_source}": row["source"] or "",
            "{i_remark}": row["remark"] or "",
            "{i_docid}": ("#%d" % row["doc_id"]) if row["doc_id"] else "",
            "{i_type}": "系统稿件" if row["doc_id"] else "自拟",
        }
        item.update(empty_doc_item)
        meta = doc_metas.get(row["doc_id"])
        if meta:
            item.update(assemble.doc_item_tokens(meta))
        items.append(item)
    try:
        source = path.read_bytes() if path is not None and path.exists() else build_builtin_docx("rundown")
        return render_docx(Source("rundown", header, items), source, reserve_policy)
    except (DocxTemplateError, OSError):
        logger.warning("串联单 DOCX 模板不可用，回退内置 Word 导出", exc_info=True)
        return None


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


def _fill_xlsx_template(rundown: Rundown, tpl: dict, path: Path,
                        reserve_policy: str = RESERVE_KEEP) -> bytes:
    """业务适配器：准备串联单头部/条目值，填充交给公共输出模块。"""
    rows = _item_rows(rundown)
    total_seconds, _bad = _duration_sum(rows)
    full_col = rundown.colname or ""
    header = {
        "{sitename}": site_name(),
        "{date}": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
        "{title}": rundown.title or "",
        "{col}": full_col,
        "{totdur}": _duration_human(total_seconds) if "duration" in tpl["cols"] else "",
    }
    item_values = [_item_token_values(row, index + 1, full_col)
                   for index, row in enumerate(rows)]
    return render_xlsx_table(
        Source("rundown", header, item_values), path, reserve_policy)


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


def _xlsx_response(rundown: Rundown, tpl: dict, xlsx_tpl_id: int = 0) -> HttpResponse:
    path, reserve_policy = resolve_template_info_for(
        source_kinds("rundown"), "xlsx", xlsx_tpl_id)
    if path is not None and path.exists():
        try:
            return _xlsx_download(rundown, _fill_xlsx_template(rundown, tpl, path, reserve_policy))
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


@role_required()
def rd_export(request):
    """串联单批量导出：勾选（ids）或日期段（from/to/col/tpl）→ ZIP / 合并文件。

    旧站先返回 JSON 再由前端打包；v2 直接由服务端生成 ZIP 与合并文档，
    不再依赖浏览器端 zip 工具。输出上限与旧站一致（50 份）。
    """
    denied = _editor_area_guard(request)
    if denied:
        return denied

    fmt = "txt" if (request.GET.get("fmt") or "").strip().lower() == "txt" else "doc"
    shape = (request.GET.get("shape") or "zip").strip().lower()
    if shape not in ("zip", "merge", "word"):
        shape = "zip"
    if shape == "word" and fmt != "txt":
        shape = "merge"
    blank_rows = min(max(to_int(request.GET.get("blank"), DEFAULT_BLANK_ROWS), 0), 20)
    tpl_override = to_int(request.GET.get("tpl"), 0)
    docx_tpl, docx_policy = resolve_template_info_for(
        source_kinds("rundown"), "docx", to_int(request.GET.get("docx_tpl"), 0))

    from_raw = (request.GET.get("from") or "").strip()
    to_raw = (request.GET.get("to") or "").strip()
    range_mode = bool(from_raw or to_raw)
    if range_mode:
        start = parse_date(from_raw) or parse_date(to_raw)
        end = parse_date(to_raw) or start
        if start is None or end is None:
            return _export_error("日期段无效")
        queryset = Rundown.objects.filter(rdate__range=(start, end))
        col_filter = (request.GET.get("col") or "").strip()
        if col_filter:
            queryset = queryset.filter(colname=col_filter)
        if tpl_override > 0:
            queryset = queryset.filter(tpl_id=tpl_override)
        ids = list(
            queryset.order_by("rdate", "id").values_list("id", flat=True)[: MAX_EXPORT + 1]
        )
        if not ids:
            return _export_error("该日期段（含栏目、模板筛选）没有串联单")
        if len(ids) > MAX_EXPORT:
            return _export_error(f"该日期段超过 {MAX_EXPORT} 份，请缩小日期范围或指定栏目")
    else:
        ids = _parse_export_ids(request.GET.get("ids"))
        if not ids:
            return _export_error("未选择串联单")
        if len(ids) > MAX_EXPORT:
            return _export_error(f"一次最多导出 {MAX_EXPORT} 份串联单")

    found = {rundown.id: rundown for rundown in Rundown.objects.filter(pk__in=ids)}
    ordered = [found[rd_id] for rd_id in ids if rd_id in found]
    if not ordered:
        return _export_error("没有符合条件的串联单")

    template_cache: dict[int, dict] = {}

    def resolve_web_tpl(rundown: Rundown) -> dict:
        tpl_id = tpl_override or to_int(rundown.tpl_id, 0)
        if tpl_id not in template_cache:
            template_cache[tpl_id] = _template_for(tpl_id)
        return template_cache[tpl_id]

    entries = []
    for rundown in ordered:
        tpl = resolve_web_tpl(rundown)
        rows = _item_rows(rundown)
        if fmt == "txt":
            entries.append(
                {
                    "id": rundown.id,
                    "paper": tpl["paper"],
                    "text": _text_export(tpl, rundown, rows),
                    "body": "",
                    "head": "",
                }
            )
        else:
            body = _export_body_html(tpl, rundown, rows, blank_rows)
            entries.append(
                {
                    "id": rundown.id,
                    "paper": tpl["paper"],
                    "text": "",
                    "body": body,
                    "head": _head_text(tpl, rundown),
                }
            )

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    count = len(entries)
    prefix = "串联单纯文本" if fmt == "txt" else "串联单导出"

    if shape == "zip":
        archive_entries = []
        for entry in entries:
            if fmt == "txt":
                archive_entries.append(
                    ArchiveEntry(
                        _export_entry_name(found[entry["id"]], "txt"),
                        ("\ufeff" + entry["text"]).encode("utf-8"),
                    )
                )
            else:
                external = rundown_docx_bytes(
                    found[entry["id"]], path=docx_tpl, reserve_policy=docx_policy)
                archive_entries.append(
                    ArchiveEntry(
                        _export_entry_name(found[entry["id"]], "docx"),
                        external or html_to_docx(entry["head"], entry["body"]),
                    )
                )
        return attachment_response(
            zip_entries(archive_entries),
            f"{prefix}_{stamp}_{count}份.zip",
            "application/zip",
        )

    if fmt == "txt" and shape == "word":
        body = "".join(
            ("" if index == 0 else '<div class="docx-page-break"></div>')
            + "".join(
                f"<p>{escape(line)}</p>" for line in (entry["text"] or "").splitlines()
            )
            for index, entry in enumerate(entries)
        )
        return attachment_response(
            html_to_docx("串联单纯文本合并导出", body),
            f"串联单纯文本合并_{stamp}_{count}份.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    if fmt == "txt":
        merged = "\ufeff" + "\r\n\r\n".join(entry["text"] for entry in entries)
        return attachment_response(
            merged.encode("utf-8"),
            f"串联单纯文本_{stamp}_{count}份.txt",
            "text/plain",
        )

    if count == 1:
        external = rundown_docx_bytes(
            ordered[0], path=docx_tpl, reserve_policy=docx_policy)
        if external is not None:
            return attachment_response(
                external,
                _export_entry_name(ordered[0], "docx"),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )

    body = '<div class="docx-page-break"></div>'.join(
        entry["body"] for entry in entries
    )
    return attachment_response(
        html_to_docx("串联单合并导出", body),
        f"串联单合并_{stamp}_{count}份.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


def _file_tpl_rows(fmt: str) -> list[dict]:
    """文件模板选择项；exists 用于在卡片与选择器里标记文件缺失。"""
    return [
        {
            "id": tpl.id,
            "name": tpl.name or "",
            "type_name": type_name_map().get(tpl.kind, tpl.kind),
            "default": tpl.is_default,
            "exists": output_tpl_path(tpl) is not None,
            "format": fmt,
        }
        for tpl in output_templates_for(source_kinds("rundown"), fmt)
    ]


def _has_legacy_file(fmt: str) -> bool:
    return any(template_path(code, fmt).exists() for code in source_kinds("rundown"))


def _selected_file_tpl(fmt: str, rows: list[dict], template_id: int) -> dict:
    """卡片展示的模板：未指定时取实际生效的那一套。"""
    row = effective_file_row(rows, template_id)
    path, _policy = resolve_template_info_for(
        source_kinds("rundown"), fmt, template_id)
    if row is None:
        return {
            "id": 0,
            "name": path.name if path is not None else "旧版单文件",
            "type_name": "旧版单文件",
            "format": fmt,
            "default": False,
            "exists": path is not None,
        }
    return {**row}


@role_required()
def rd_print(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    legacy_templates = [
        {"id": t.id, "name": t.name or ""}
        for t in RundownTpl.objects.order_by("id")
    ]
    docx_rows = _file_tpl_rows("docx")
    xlsx_rows = _file_tpl_rows("xlsx")
    choices = build_print_choices(
        legacy_templates=legacy_templates,
        docx_templates=docx_rows,
        xlsx_templates=xlsx_rows,
        docx_legacy=_has_legacy_file("docx"),
        xlsx_legacy=_has_legacy_file("xlsx"),
    )
    current = select_print_choice(
        choices,
        out=(request.GET.get("out") or "").strip().lower(),
        legacy_tpl_id=to_int(request.GET.get("tpl"), 0),
        legacy_tpl_present="tpl" in request.GET,
        docx_tpl_id=to_int(request.GET.get("docx_tpl"), 0),
        docx_tpl_present="docx_tpl" in request.GET,
        xlsx_tpl_id=to_int(request.GET.get("xlsx_tpl"), 0),
        xlsx_tpl_present="xlsx_tpl" in request.GET,
    )
    output_mode = current.mode

    # 旧版网页版式始终解析一份：网页模式要用它排版，其它模式仍用它做 HTML/文本导出。
    tpl = _template_for(to_int(request.GET.get("tpl"), 0) or rundown.tpl_id)
    blank_rows = to_int(request.GET.get("blank"), 8)
    blank_rows = min(max(blank_rows, 0), 20)
    if (request.GET.get("reserve") or "").strip().lower() == "trim":
        blank_rows = 0

    selected_file_tpl = None
    file_tpl_pdf = False
    docx_tpl_id = 0
    xlsx_tpl_id = 0
    head_line = _head_text(tpl, rundown)
    if output_mode == "web":
        rows, print_rows, blank_cells, total_seconds, bad = _print_payload(
            rundown, tpl, blank_rows)
        ed_data = {
            "rd": rundown.id,
            "cols": tpl["cols"],
            "ids": [row["id"] for row in rows],
        }
    else:
        fmt = output_mode
        rows = []
        print_rows, blank_cells = [], []
        total_seconds, bad = 0, 0
        ed_data = {}
        selected_file_tpl = _selected_file_tpl(
            fmt, docx_rows if fmt == "docx" else xlsx_rows, current.template_id)
        file_tpl_pdf = bool(
            fmt == "docx" and office_pdf.available() and selected_file_tpl["exists"])
        if fmt == "docx":
            docx_tpl_id = selected_file_tpl["id"]
        else:
            xlsx_tpl_id = selected_file_tpl["id"]

    return render(
        request,
        "rundown/print.html",
        {
            "rd": rundown,
            "rd_date": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
            "back_url": reverse("rd_edit", args=[rundown.id]),
            "back_label": "返回编排",
            "tpl": tpl,
            "col_labels": COL_LABELS,
            "print_cols": [COL_LABELS[key] for key in tpl["cols"]],
            "print_rows": print_rows,
            "blank_rows": blank_cells,
            "head_line": head_line,
            "show_duration": "duration" in tpl["cols"],
            "total_duration": _duration_human(total_seconds),
            "bad_duration": bad,
            "paper": tpl["paper"],
            "sign_lines": _sign_lines(tpl),
            "signstyle": tpl["signstyle"],
            "sign_inline": tpl["signstyle"] == 1,
            "sign_name_span": max(0, len(tpl["cols"]) - 2),
            "pdf_available": office_pdf.available(),
            "output_mode": output_mode,
            "output_value": current.value,
            "output_choices": [row.as_dict() for row in choices],
            "selected_file_tpl": selected_file_tpl,
            "docx_tpl_id": docx_tpl_id,
            "xlsx_tpl_id": xlsx_tpl_id,
            "file_tpl_pdf": file_tpl_pdf,
            "ed_data": ed_data,
        },
    )


@role_required()
def rd_pdf(request, rd_id: int):
    """把填充后的 Word 模板转成 PDF，供浏览器内预览或直接打印（F3）。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    docx_tpl_id = to_int(request.GET.get("docx_tpl"), 0)
    path, policy = resolve_template_info_for(source_kinds("rundown"), "docx", docx_tpl_id)
    data = rundown_docx_bytes(
        rundown, use_builtin=True, path=path, reserve_policy=policy)
    if data is None:
        return HttpResponse("串联单 Word 模板不可用", status=503,
                            content_type="text/plain; charset=utf-8")
    try:
        pdf = office_pdf.convert_to_pdf(data, ".docx")
    except office_pdf.PdfConversionError as exc:
        return HttpResponse(str(exc), status=503, content_type="text/plain; charset=utf-8")
    stamp = rundown.rdate.strftime("%Y%m%d") if rundown.rdate else datetime.now().strftime("%Y%m%d")
    name = f"串联单_{stamp}_{rundown.title or '未命名'}.pdf"
    return inline_pdf_response(pdf, clean_filename(name, "pdf", fallback="串联单.pdf"))


@role_required()
def rd_xlsx(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    tpl = _template_for(to_int(request.GET.get("tpl"), 0) or rundown.tpl_id)
    return _xlsx_response(
        rundown, tpl, to_int(request.GET.get("xlsx_tpl"), 0))
