"""稿件集合（审播单）输出：打印页与 DOCX / XLSX / PDF 导出。

只负责「把选中的稿件套进模板并产出文件」；拣选与元数据编辑在 `docform_views`，
公共取值在 `docform_common`。
"""

from __future__ import annotations

import html
import io
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from core import office_pdf, rbac
from core.common import parse_ids, to_int
from core.decorators import role_required
from core.docform_common import (
    TAG_RE,
    _doc_values,
    _editor_guard,
    _load_docs,
)
from core.http_utils import (
    DOCX_CONTENT_TYPE,
    attachment_response,
    clean_filename,
    inline_pdf_response,
    xlsx_response,
)
from core.formtypes import source_kinds, title_prefix_for, type_name_map
from core.models import Doc, OutputTpl
from core.output.docx import DocxTemplateError, build_builtin_docx
from core.output.pipeline import render_docx, render_xlsx_docform
from core.output.print_options import (
    build_print_choices,
    effective_file_row,
    select_print_choice,
)
from core.output.sources import Source
from core.output.templates import (
    RESERVE_KEEP,
    output_templates_for,
    output_tpl_path,
    resolve_template_info_for,
)
from core.siteconfig import site_name
from core.tagconfig import platform_cfg


def _file_tpls(fmt: str) -> list[dict]:
    return [
        {
            "id": tpl.id,
            "name": tpl.name or "",
            "type_name": type_name_map().get(tpl.kind, tpl.kind),
            "default": tpl.is_default,
            "exists": output_tpl_path(tpl) is not None,
            "format": fmt,
        }
        for tpl in output_templates_for(source_kinds("docform"), fmt)
    ]


def _file_tpl_id(request, fmt: str) -> int:
    """导出参数里选的模板 id；未选或不属于该格式时返回 0（走默认解析）。"""
    param = "xlsx_tpl" if fmt == "xlsx" else "docx_tpl"
    pk = to_int(request.GET.get(param), 0)
    if pk <= 0:
        return 0
    return pk if OutputTpl.objects.filter(
        pk=pk, kind__in=source_kinds("docform"), fmt=fmt).exists() else 0


def _file_template_info(request, fmt: str) -> tuple[Path | None, str]:
    return resolve_template_info_for(
        source_kinds("docform"), fmt, _file_tpl_id(request, fmt))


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


def _print_context(request, ids_value: list[str]):
    ids = parse_ids(ids_value)
    if not ids:
        return None, None
    ids = ids[:100]
    docs = _load_docs(ids)

    docx_rows = _file_tpls("docx")
    xlsx_rows = _file_tpls("xlsx")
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
    return {
        "count": len(docs),
        "ids_csv": ",".join(str(doc.id) for doc in docs),
        "back_url": _picker_back_url(request, [doc.id for doc in docs]),
        "back_label": "返回选择",
        "edit_url": _picker_edit_url(request, [doc.id for doc in docs]),
        "can_meta": rbac.has_perm(request.user, "docform.meta"),
        "output_mode": output_mode,
        "output_value": current.value,
        "output_choices": [row.as_dict() for row in choices],
        "selected_file_tpl": selected_file_tpl,
        "docx_tpl_id": selected_file_tpl["id"] if output_mode == "docx" else 0,
        "xlsx_tpl_id": selected_file_tpl["id"] if output_mode == "xlsx" else 0,
        "file_tpl_pdf": file_tpl_pdf,
    }, docs


def _picker_query(request, ids: list[int] | None = None, meta: bool = False) -> str:
    params = [
        (key, request.GET.get(key))
        for key in ("kw", "type", "status", "gj")
        if request.GET.get(key)
    ]
    if ids:
        params.append(("ids", ",".join(str(value) for value in ids)))
    if meta:
        params.append(("meta", "1"))
    return reverse("docform_picker") + ("?" + urlencode(params) if params else "")


def _picker_back_url(request, ids: list[int] | None = None) -> str:
    """从打印页返回拣选页时保留本次筛选与勾选。"""
    return _picker_query(request, ids)


def _picker_edit_url(request, ids: list[int] | None = None) -> str:
    """去校对：回到拣选页并自动打开批量改元数据。"""
    return _picker_query(request, ids, meta=True)


@role_required()
def docform_print(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("docform_picker")
    context["pdf_available"] = office_pdf.available()
    return render(request, "output/docform_print.html", context)


def _plain(text: str) -> str:
    return html.unescape(TAG_RE.sub(" ", text or "")).strip()


def _docform_items(context: dict, docs) -> list[dict]:
    """把稿件整理成文件模板条目令牌；Word / Excel 共用同一字段契约。"""
    platforms = platform_cfg()
    names = {key: value[0] for key, value in platforms.items()}
    items = []
    for index, doc in enumerate(docs, start=1):
        values = _doc_values(doc, title_prefix_for("docform"), names)
        plain_content = _plain(values["content"])
        items.append({
            "{i_seq}": str(index),
            "{i_title}": values["title_raw"],
            "{i_title_full}": values["title"],
            "{i_reporter}": values["reporter"],
            "{i_gjdate}": values["gjdata"],
            "{i_doctype}": values["doctype"],
            "{i_type}": names.get(int(doc.type or 0), "标准"),
            "{i_tags}": values["tags"],
            "{i_status}": values["status"],
            "{i_docid}": values["docid"],
            "{i_content}": plain_content,
            "{i_doc_id}": values["docid"],
            "{i_doc_title}": values["title_raw"],
            "{i_doc_reporter}": values["reporter"],
            "{i_doc_gjdate}": values["gjdata"],
            "{i_doc_doctype}": values["doctype"],
            "{i_doc_type}": names.get(int(doc.type or 0), "标准"),
            "{i_doc_tags}": values["tags"],
            "{i_doc_status}": values["status"],
            "{i_doc_content}": plain_content,
        })
    return items


def _docform_header(context: dict, docs) -> dict[str, str]:
    now = datetime.now()
    date_text = now.strftime("%Y-%m-%d")
    generated = now.strftime("%Y-%m-%d %H:%M")
    count = str(context.get("count") or len(docs))
    tplname = (context.get("selected_file_tpl") or {}).get("name", "")
    header = {
        "{sitename}": site_name(),
        "{date}": date_text,
        "{count}": count,
        "{tplname}": tplname,
        "{generated_at}": generated,
    }
    header.update({
        "{df_sitename}": header["{sitename}"],
        "{df_date}": date_text,
        "{df_count}": count,
        "{df_tplname}": tplname,
        "{df_generated_at}": generated,
    })
    return header


def _docform_xlsx_from_template(context: dict, docs, path: Path,
                                reserve_policy: str = RESERVE_KEEP) -> bytes:
    """业务适配器：准备稿件集合头部/条目值，填充交给公共输出模块。"""
    header = _docform_header(context, docs)
    items = _docform_items(context, docs)
    return render_xlsx_docform(
        Source("docform", header, items), path, reserve_policy)


def _docform_builtin_xlsx(context: dict, docs) -> bytes:
    """无文件模板时的内置版式：表头 + 稿件列表 + 签字行。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    header = _docform_header(context, docs)
    items = _docform_items(context, docs)
    columns = [
        ("{i_seq}", "序号", 6),
        ("{i_title_full}", "稿件标题", 50),
        ("{i_reporter}", "记者", 18),
        ("{i_gjdate}", "播出日期", 12),
        ("{i_doctype}", "稿件类型", 14),
        ("{i_status}", "审稿状态", 10),
        ("{i_tags}", "标签", 24),
    ]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "审播单"
    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    last_col = get_column_letter(len(columns))
    sheet.merge_cells(f"A1:{last_col}1")
    sheet["A1"] = f"{header['{sitename}']} 审播单"
    sheet["A1"].font = Font(name="宋体", size=15, bold=True)
    sheet["A1"].alignment = center
    sheet["A1"].border = border

    sheet.merge_cells(f"A2:{last_col}2")
    sheet["A2"] = f"生成日期：{header['{date}']}　共 {header['{count}']} 篇"
    sheet["A2"].font = Font(name="宋体", size=11)
    sheet["A2"].alignment = left
    sheet["A2"].border = border

    header_row = 3
    header_fill = PatternFill("solid", fgColor="EEEEEE")
    for index, (_token, label, width) in enumerate(columns, start=1):
        cell = sheet.cell(row=header_row, column=index, value=label)
        cell.font = Font(name="宋体", size=11, bold=True)
        cell.alignment = center
        cell.border = border
        cell.fill = header_fill
        sheet.column_dimensions[get_column_letter(index)].width = width

    for row_index, item in enumerate(items, start=header_row + 1):
        for col_index, (token, _label, _width) in enumerate(columns, start=1):
            cell = sheet.cell(row=row_index, column=col_index, value=item.get(token, ""))
            cell.font = Font(name="宋体", size=11)
            cell.border = border
            cell.alignment = center if token in ("{i_seq}", "{i_gjdate}", "{i_status}") else left

    sign_row = header_row + len(items) + 1
    sheet.merge_cells(start_row=sign_row, start_column=1, end_row=sign_row, end_column=len(columns))
    sheet.cell(row=sign_row, column=1, value="初审：________　复审：________　终审：________")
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
    return stream.getvalue()


def _docform_docx_bytes(context: dict, docs: list[Doc], path: Path | None = None,
                        reserve_policy: str = RESERVE_KEEP) -> bytes:
    """当前稿件按 Word 文件模板填充；模板缺失或损坏时回退内置版式。"""
    header = _docform_header(context, docs)
    items = _docform_items(context, docs)
    if path is None:
        path, reserve_policy = resolve_template_info_for(source_kinds("docform"), "docx")
    source = path.read_bytes() if path is not None and path.exists() else build_builtin_docx("docform")
    try:
        return render_docx(Source("docform", header, items), source, reserve_policy)
    except DocxTemplateError:
        return render_docx(
            Source("docform", header, items), build_builtin_docx("docform"), reserve_policy)


@role_required()
def docform_docx(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("docform_picker")

    docx_path, docx_policy = _file_template_info(request, "docx")
    data = _docform_docx_bytes(context, docs, docx_path, docx_policy)
    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.docx"
    return attachment_response(
        data, clean_filename(name, "docx", fallback="审播单.docx"), DOCX_CONTENT_TYPE)


@role_required()
def docform_pdf(request):
    """把填充后的 Word 模板转成 PDF，供浏览器内预览或直接打印（F3）。"""
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("docform_picker")

    docx_path, docx_policy = _file_template_info(request, "docx")
    try:
        pdf = office_pdf.convert_to_pdf(
            _docform_docx_bytes(context, docs, docx_path, docx_policy), ".docx")
    except office_pdf.PdfConversionError as exc:
        return HttpResponse(str(exc), status=503, content_type="text/plain; charset=utf-8")
    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.pdf"
    return inline_pdf_response(pdf, clean_filename(name, "pdf", fallback="审播单.pdf"))


@role_required()
def docform_xlsx(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("docform_picker")

    template_path, reserve_policy = _file_template_info(request, "xlsx")
    if template_path is not None and template_path.exists():
        data = _docform_xlsx_from_template(context, docs, template_path, reserve_policy)
    else:
        data = _docform_builtin_xlsx(context, docs)
    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.xlsx"
    return xlsx_response(data, clean_filename(name, "xlsx", fallback="审播单.xlsx"))
