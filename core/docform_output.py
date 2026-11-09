"""稿件集合（审播单）输出：打印页与 DOCX / XLSX / PDF 导出。

只负责「把选中的稿件套进模板并产出文件」；拣选与元数据编辑在 `docform_views`，
公共取值与模板装载在 `docform_common`。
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
    _build_doc_payload,
    _doc_values,
    _editor_guard,
    _load_docs,
    _template_for,
)
from core.http_utils import (
    DOCX_CONTENT_TYPE,
    attachment_response,
    clean_filename,
    inline_pdf_response,
    set_attachment,
    xlsx_response,
)
from core.formtypes import source_kinds, title_prefix_for, type_name_map
from core.models import Doc, DocformTpl, OutputTpl
from core.output.docx import DocxTemplateError, build_builtin_docx
from core.output.html import paginate_pairs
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
    template_path,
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


def _print_context(request, ids_value: list[str]):
    ids = parse_ids(ids_value)
    if not ids:
        return None, None
    ids = ids[:100]
    tpl = _template_for(to_int(request.GET.get("tpl"), 0))
    platforms = platform_cfg()
    docs = _load_docs(ids)
    payloads = [_build_doc_payload(doc, tpl, platforms) for doc in docs]

    legacy_templates = [
        {"id": row.id, "name": row.name or ""}
        for row in DocformTpl.objects.order_by("id")
    ]
    docx_rows = _file_tpls("docx")
    xlsx_rows = _file_tpls("xlsx")
    choices = build_print_choices(
        legacy_templates=legacy_templates,
        docx_templates=docx_rows,
        xlsx_templates=xlsx_rows,
        docx_legacy=any(
            template_path(code, "docx").exists() for code in source_kinds("docform")),
        xlsx_legacy=any(
            template_path(code, "xlsx").exists() for code in source_kinds("docform")),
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
    selected_file_tpl = None
    file_tpl_pdf = False
    docx_tpl_id = 0
    xlsx_tpl_id = 0
    if current.mode != "web":
        fmt = current.mode
        rows = docx_rows if fmt == "docx" else xlsx_rows
        path, _policy = resolve_template_info_for(
            source_kinds("docform"), fmt, current.template_id)
        row = effective_file_row(rows, current.template_id)
        if row is None:
            selected_file_tpl = {
                "id": 0,
                "name": path.name if path is not None else "旧版单文件",
                "type_name": "旧版单文件",
                "format": fmt,
                "default": False,
                "exists": path is not None,
            }
        else:
            selected_file_tpl = dict(row)
        if fmt == "docx":
            docx_tpl_id = selected_file_tpl["id"]
            file_tpl_pdf = bool(office_pdf.available() and selected_file_tpl["exists"])
        else:
            xlsx_tpl_id = selected_file_tpl["id"]
    return {
        "pages": paginate_pairs(payloads),
        "tpl": tpl,
        "paper": tpl["paper"],
        "count": len(payloads),
        "ids_csv": ",".join(str(doc.id) for doc in docs),
        "back_url": _picker_back_url(request, [doc.id for doc in docs]),
        "back_label": "返回选择",
        "edit_url": _picker_edit_url(request, [doc.id for doc in docs]),
        "can_meta": rbac.has_perm(request.user, "docform.meta"),
        "output_mode": current.mode,
        "output_value": current.value,
        "output_choices": [row.as_dict() for row in choices],
        "selected_file_tpl": selected_file_tpl,
        "docx_tpl_id": docx_tpl_id,
        "xlsx_tpl_id": xlsx_tpl_id,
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
    context["offline"] = (request.GET.get("dl") or "") == "1"
    context["pdf_available"] = office_pdf.available()
    if context["offline"]:
        # 离线 HTML 下载只产出旧版网页版式；不加载文件模板卡片与工具条。
        context["output_mode"] = "web"
        context["output_value"] = "web:0"
        context["selected_file_tpl"] = None
        context["file_tpl_pdf"] = False
        context["docx_tpl_id"] = 0
        context["xlsx_tpl_id"] = 0
    response = render(request, "output/docform_print.html", context)
    if context["offline"]:
        name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.html"
        set_attachment(response, clean_filename(name, "html", fallback="审播单.html"))
    return response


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
    tplname = (context.get("tpl") or {}).get("name", "")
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

    # 上传了 XLSX 模板就用它（列表式版式，便于在 Excel 里二次调整）；
    # 否则保持原有「A5 对切表单」内置版式。
    template_path, reserve_policy = _file_template_info(request, "xlsx")
    if template_path is not None and template_path.exists():
        data = _docform_xlsx_from_template(context, docs, template_path, reserve_policy)
        name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.xlsx"
        return xlsx_response(data, clean_filename(name, "xlsx", fallback="审播单.xlsx"))

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.pagebreak import Break

    tpl = context["tpl"]
    pages = context["pages"]
    payloads = [
        payload
        for page in pages
        for payload in (page["a"], page["b"])
        if payload is not None
    ]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "审播单"
    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    label_fill = PatternFill("solid", fgColor="F2F2F2")
    row_number = 1

    for payload_index, payload in enumerate(payloads):
        grid_cols = payload["grid_cols"]
        sheet.merge_cells(start_row=row_number, start_column=1, end_row=row_number, end_column=grid_cols)
        cell = sheet.cell(row=row_number, column=1, value=payload["head"])
        cell.font = Font(name="宋体", size=15, bold=True)
        cell.alignment = center
        cell.border = border
        sheet.row_dimensions[row_number].height = 30
        row_number += 1
        for row in payload["rows"]:
            col_index = 1
            for item in row["cells"]:
                label_cell = sheet.cell(row=row_number, column=col_index, value=item["label"])
                label_cell.font = Font(name="宋体", size=11, bold=True)
                label_cell.alignment = center
                label_cell.border = border
                label_cell.fill = label_fill
                col_index += 1
                end_col = col_index + item["colspan"] - 1
                if end_col > col_index:
                    sheet.merge_cells(start_row=row_number, start_column=col_index, end_row=row_number, end_column=end_col)
                value_cell = sheet.cell(row=row_number, column=col_index, value=_plain(item["value"]))
                value_cell.font = Font(name="宋体", size=11)
                value_cell.alignment = left
                value_cell.border = border
                col_index = end_col + 1
            sheet.row_dimensions[row_number].height = max(20, row["height"] * 0.75)
            row_number += 1
        if payload_index < len(payloads) - 1:
            sheet.row_breaks.append(Break(id=row_number - 1))
        row_number += 1

    max_grid = max((payload["grid_cols"] for payload in payloads), default=2)
    widths = {1: 18, 2: 30}
    for index in range(1, max_grid + 1):
        sheet.column_dimensions[get_column_letter(index)].width = widths.get(index, 16)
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
    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.xlsx"
    return xlsx_response(stream.getvalue(), clean_filename(name, "xlsx", fallback="审播单.xlsx"))
