"""串联单输出：打印页、Word / 文本 / ZIP 批量导出、PDF 与 XLSX。

与排单（rd_list / rd_edit）解耦：排单只依赖 `core.rd_common` 的域数据；
本模块才依赖 DOCX / XLSX 填充、PDF 转换与归档等公共输出能力。
"""

from __future__ import annotations

import io
import logging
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
from core.http_utils import attachment_response, clean_filename, inline_pdf_response, pdf_stage_response
from core.formtypes import source_kinds, type_name_map
from core.models import Rundown
from core.output import assemble, html as html_layout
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
)
from core.rd_common import (
    COL_LABELS,
    EDIT_KEYS,
    _duration_human,
    _duration_sum,
    _editor_area_guard,
    _head_text,
    _item_rows,
    _parse_export_ids,
)
from core.siteconfig import site_name

logger = logging.getLogger("oa.templates")

MAX_EXPORT = 50

DEFAULT_BLANK_ROWS = 8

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


def _export_body_html(rd: Rundown, rows: list[dict], blank_rows: int) -> str:
    subline = "播出日期：" + (rd.rdate.strftime("%Y-%m-%d") if rd.rdate else "")
    total_seconds, bad = _duration_sum(rows)
    subline += "　总时长：" + _duration_human(total_seconds)
    if bad:
        subline += f"（另有 {bad} 条时长待核）"
    return html_layout.rundown_document_html(
        head=_head_text(rd), subline=subline, columns=EDIT_KEYS,
        labels=COL_LABELS, rows=rows, full_col=rd.colname or "",
        blank_rows=blank_rows, sign_lines=["制作", "审核"], sign_style=0)


def _text_export(rd: Rundown, rows: list[dict]) -> str:
    """按内置 txthead/txtitem 令牌合成纯文本。"""
    total_seconds, bad = _duration_sum(rows)
    duration = _duration_human(total_seconds)
    if bad:
        duration += f"（另有 {bad} 条待核）"
    full_col = rd.colname or ""
    item_rows = [
        {
            "{seq}": str(seq),
            "{title}": row["title"] or "",
            "{colname}": row["colname"] or full_col,
            "{dur}": row["duration"] or "",
            "{remark}": row["remark"] or "",
        }
        for seq, row in enumerate(rows, start=1)
    ]
    return html_layout.text_document(
        head_pattern="",
        item_pattern="",
        head_values={
            "{sitename}": site_name(),
            "{colname}": full_col,
            "{date}": rd.rdate.strftime("%Y-%m-%d") if rd.rdate else "",
            "{duration}": duration,
            "{title}": rd.title or "",
        },
        item_rows=item_rows,
    )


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


def _fill_xlsx_template(rundown: Rundown, path: Path,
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
        "{totdur}": _duration_human(total_seconds),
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


def _xlsx_response(rundown: Rundown, xlsx_tpl_id: int = 0) -> HttpResponse:
    path, reserve_policy = resolve_template_info_for(
        source_kinds("rundown"), "xlsx", xlsx_tpl_id)
    if path is not None and path.exists():
        try:
            return _xlsx_download(rundown, _fill_xlsx_template(rundown, path, reserve_policy))
        except Exception:  # noqa: BLE001 —— 模板损坏时回退内置版式
            pass
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    rows = _item_rows(rundown)
    total_seconds, _bad = _duration_sum(rows)
    columns = EDIT_KEYS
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
    sheet["A1"] = _head_text(rundown)
    sheet["A1"].font = Font(name="宋体", size=15, bold=True)
    sheet["A1"].alignment = center
    sheet["A1"].border = border

    subline = f"播出日期：{rundown.rdate.strftime('%Y-%m-%d') if rundown.rdate else ''}"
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

    sign_row = header_row + len(rows) + 1
    sheet.merge_cells(start_row=sign_row, start_column=1, end_row=sign_row, end_column=ncols)
    sheet.cell(row=sign_row, column=1, value="　　制作：________　　审核：________")
    sheet.cell(row=sign_row, column=1).border = border
    sheet.cell(row=sign_row, column=1).alignment = left

    sheet.freeze_panes = f"A{header_row + 1}"
    sheet.print_title_rows = f"{header_row}:{header_row}"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.orientation = "landscape"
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
        ids = list(
            queryset.order_by("rdate", "id").values_list("id", flat=True)[: MAX_EXPORT + 1]
        )
        if not ids:
            return _export_error("该日期段（含栏目筛选）没有串联单")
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

    entries = []
    for rundown in ordered:
        rows = _item_rows(rundown)
        if fmt == "txt":
            entries.append(
                {
                    "id": rundown.id,
                    "text": _text_export(rundown, rows),
                    "body": "",
                    "head": "",
                }
            )
        else:
            body = _export_body_html(rundown, rows, blank_rows)
            entries.append(
                {
                    "id": rundown.id,
                    "text": "",
                    "body": body,
                    "head": _head_text(rundown),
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


def _selected_file_tpl(fmt: str, rows: list[dict], template_id: int) -> dict:
    """卡片展示的模板；未指定时取实际生效的那一套，没有则系统内置。"""
    row = effective_file_row(rows, template_id)
    if row is None:
        return {
            "id": 0,
            "name": "系统内置版式",
            "type_name": "系统内置",
            "format": fmt,
            "default": False,
            "exists": True,
        }
    return dict(row)


@role_required()
def rd_print(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    docx_rows = _file_tpl_rows("docx")
    xlsx_rows = _file_tpl_rows("xlsx")
    choices = build_print_choices(
        docx_templates=docx_rows,
        xlsx_templates=xlsx_rows,
        xlsx_available=True,
    )
    current = select_print_choice(
        choices,
        out=(request.GET.get("out") or "").strip().lower(),
        docx_tpl_id=to_int(request.GET.get("docx_tpl"), 0),
        docx_tpl_present="docx_tpl" in request.GET,
        xlsx_tpl_id=to_int(request.GET.get("xlsx_tpl"), 0),
        xlsx_tpl_present="xlsx_tpl" in request.GET,
    )
    output_mode = current.mode
    selected_file_tpl = _selected_file_tpl(
        output_mode,
        docx_rows if output_mode == "docx" else xlsx_rows,
        current.template_id,
    )
    # 没有文件模板时也能由系统内置 Word 版式转 PDF。
    file_tpl_pdf = bool(output_mode == "docx" and office_pdf.available())
    docx_tpl_id = selected_file_tpl["id"] if output_mode == "docx" else 0
    xlsx_tpl_id = selected_file_tpl["id"] if output_mode == "xlsx" else 0

    return render(
        request,
        "output/rundown_print.html",
        {
            "rd": rundown,
            "rd_date": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
            "back_url": reverse("rd_edit", args=[rundown.id]),
            "back_label": "返回编排",
            "pdf_available": office_pdf.available(),
            "output_mode": output_mode,
            "output_value": current.value,
            "output_choices": [row.as_dict() for row in choices],
            "selected_file_tpl": selected_file_tpl,
            "docx_tpl_id": docx_tpl_id,
            "xlsx_tpl_id": xlsx_tpl_id,
            "file_tpl_pdf": file_tpl_pdf,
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
    if (request.GET.get("raw") or "").strip() == "1":
        return inline_pdf_response(pdf, clean_filename(name, "pdf", fallback="串联单.pdf"))
    return pdf_stage_response(request, pdf, title=name)


@role_required()
def rd_xlsx(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    return _xlsx_response(rundown, to_int(request.GET.get("xlsx_tpl"), 0))
