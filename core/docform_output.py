"""稿件集合（审播单）输出：打印页与 DOCX / XLSX / PDF 导出。

只负责「把选中的稿件套进模板并产出文件」；稿件选择在稿件库多选态完成，
公共取值在 `docform_common`。
"""

from __future__ import annotations

import html
import io
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from core import office_pdf
from core.common import parse_ids, to_int
from core.forms import DocformOverridesForm
from core.print_corrections import (
    VERSION as CORRECTION_VERSION,
    PayloadError,
    decode as decode_corrections,
    docform_overrides,
    encode as encode_corrections,
)
from core.docform_common import (
    TAG_RE,
    _doc_values,
    _editor_guard,
    _load_docs,
)
from core.http_utils import (
    DOCX_CONTENT_TYPE,
    ODS_CONTENT_TYPE,
    ODT_CONTENT_TYPE,
    attachment_response,
    clean_filename,
    inline_pdf_response,
    pdf_stage_response,
    xlsx_response,
)
from core.formtypes import source_kinds, title_prefix_for
from core.models import Doc, OutputTpl
from core.output.docx import DocxTemplateError, build_builtin_docx
from core.output.pipeline import render_docx, render_xlsx_docform
from core.output.sources import Source
from core.output.templates import RESERVE_KEEP, resolve_template_info_for
from core.output.xml_text import xml_text
from core.siteconfig import site_name
from core import platforms as platform_service

# 打印校订：一次最多打开多少篇的校订表（零星修改，不做批量改元数据）
MAX_PROOF = 50
STATUS_TEXT = {"0": "未审", "1": "已通过", "2": "未通过"}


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


def _file_tpl_name(fmt: str, tpl_id: int = 0) -> str:
    """当前格式实际使用的模板名；没有文件模板时返回「系统内置版式」。"""
    rows = OutputTpl.objects.filter(kind__in=source_kinds("docform"), fmt=fmt)
    row = rows.filter(pk=tpl_id).first() if tpl_id else None
    row = row or rows.filter(is_default=True).first() or rows.order_by("id").first()
    return (row.name or "") if row is not None else "系统内置版式"


def _docs_context(ids_value: list[str], user=None):
    ids = parse_ids(ids_value)[:100]
    if not ids:
        return None, None
    docs = _load_docs(ids, user)
    if not docs:
        return None, None
    return {
        "count": len(docs),
        "ids_csv": ",".join(str(doc.id) for doc in docs),
        "tplname": "",
    }, docs


@login_required
def docform_print(request):
    """打印入口：直接进入 PDF.js 承载页，不再经过中间预览页。"""
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _docs_context(values, request.user)
    if not context or not docs:
        return redirect("docs_list")
    params = {"ids": context["ids_csv"]}
    tpl = (request.GET.get("docx_tpl") or "").strip()
    if tpl:
        params["docx_tpl"] = tpl
    return redirect(reverse("docform_pdf") + "?" + urlencode(params))


def _plain(text: str) -> str:
    return html.unescape(TAG_RE.sub(" ", text or "")).strip()


def _docform_items(context: dict, docs, overrides: dict | None = None) -> list[dict]:
    """把稿件整理成文件模板条目令牌；文字/表格共用同一字段契约。

    ``overrides`` 是打印校订层（``{doc_id: {field: value}}``），只在本次
    渲染时覆盖取值，不触碰稿件本身。
    """
    from core import review as review_service

    review_snapshot = review_service.load_snapshot()
    items = []
    for index, doc in enumerate(docs, start=1):
        values = _doc_values(
            doc, title_prefix_for("docform"), snapshot=review_snapshot
        )
        correction = (overrides or {}).get(str(doc.id), {})
        platform = platform_service.platform_for_doc(doc.platform)
        if "platform" in correction:
            chosen = platform_service.resolve_platform(correction["platform"])
            if chosen is not None:
                platform = chosen
        type_name = platform["name"]
        doctype = platform_service.doctype_label(platform)
        if "title" in correction:
            # 校订框里显示的就是打印标题（已含平台/标签前缀），改后整串以输入为准
            values["title_raw"] = correction["title"]
            values["title"] = correction["title"]
        if "reporter" in correction:
            values["reporter"] = correction["reporter"]
        if "gjdate" in correction:
            values["gjdata"] = correction["gjdate"]
        if "status" in correction:
            values["status"] = STATUS_TEXT.get(correction["status"], values["status"])
        if "tags" in correction:
            values["tags"] = correction["tags"]
        plain_content = _plain(values["content"])
        items.append({
            "{i_seq}": str(index),
            "{i_title}": values["title_raw"],
            "{i_title_full}": values["title"],
            "{i_reporter}": values["reporter"],
            "{i_gjdate}": values["gjdata"],
            "{i_doctype}": doctype,
            "{i_type}": type_name,
            "{i_tags}": values["tags"],
            "{i_status}": values["status"],
            "{i_docid}": values["docid"],
            "{i_content}": plain_content,
            "{i_doc_id}": values["docid"],
            "{i_doc_title}": values["title_raw"],
            "{i_doc_reporter}": values["reporter"],
            "{i_doc_gjdate}": values["gjdata"],
            "{i_doc_doctype}": doctype,
            "{i_doc_type}": type_name,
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
    tplname = context.get("tplname", "")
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
    # 模板名来自数据库；XLSX 写出同样会拒绝控制字符，头部统一收敛
    return {key: xml_text(value) for key, value in header.items()}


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
                        reserve_policy: str = RESERVE_KEEP,
                        overrides: dict | None = None) -> bytes:
    """当前稿件按文档文件模板填充；模板缺失或损坏时回退内置版式。"""
    header = _docform_header(context, docs)
    items = _docform_items(context, docs, overrides)
    if path is None:
        path, reserve_policy = resolve_template_info_for(source_kinds("docform"), "docx")
    source = path.read_bytes() if path is not None and path.exists() else build_builtin_docx("docform")
    try:
        return render_docx(Source("docform", header, items), source, reserve_policy)
    except DocxTemplateError:
        return render_docx(
            Source("docform", header, items), build_builtin_docx("docform"), reserve_policy)


@login_required
def docform_docx(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _docs_context(values, request.user)
    if not context or not docs:
        return redirect("docs_list")

    docx_path, docx_policy = _file_template_info(request, "docx")
    context["tplname"] = _file_tpl_name("docx", _file_tpl_id(request, "docx"))
    data = _docform_docx_bytes(context, docs, docx_path, docx_policy)
    out_fmt = (request.GET.get("fmt") or "docx").strip().lower()
    out_fmt = "odt" if out_fmt == "odt" else "docx"
    if out_fmt == "odt":
        try:
            data = office_pdf.convert_format(data, ".docx", "odt")
        except office_pdf.PdfConversionError as exc:
            return HttpResponse(str(exc), status=503, content_type="text/plain; charset=utf-8")
    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.{out_fmt}"
    return attachment_response(
        data, clean_filename(name, out_fmt, fallback="审播单." + out_fmt),
        ODT_CONTENT_TYPE if out_fmt == "odt" else DOCX_CONTENT_TYPE)


def _docform_overrides_from_post(request, docs) -> dict:
    """从校订表提交的 ``f_<id>_<field>`` 收集覆盖值（白名单/长度由公共层校验）。"""
    raw = DocformOverridesForm(request.POST, docs=docs).raw_fields()
    return docform_overrides(
        {"d": raw}, [doc.id for doc in docs], platform_values=_platform_values()
    )


def _platform_values() -> set[str]:
    values: set[str] = set()
    for item in platform_service.all_platforms():
        values.add(item["code"])
    return values


def _docform_overrides_from_get(request, docs) -> dict:
    """从承载页 URL 的 ``ov`` 还原覆盖值；空参数表示未做校订。"""
    raw = (request.GET.get("ov") or "").strip()
    if not raw:
        return {}
    return docform_overrides(
        decode_corrections(raw), [doc.id for doc in docs],
        platform_values=_platform_values(),
    )


@login_required
def docform_proof_data(request):
    """校订表数据：返回选中稿件当前可打印字段（只读快照，不回写）。"""
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    ids = parse_ids(values)
    if not ids:
        return JsonResponse({"ok": False, "msg": "没有可校订的稿件"}, status=400,
                            json_dumps_params={"ensure_ascii": False})
    if len(ids) > MAX_PROOF:
        return JsonResponse(
            {"ok": False, "msg": f"一次最多校订 {MAX_PROOF} 篇，请缩小选择范围"},
            status=400, json_dumps_params={"ensure_ascii": False})
    # 校订表不显示正文：跳过 DocContent/DocPlain，避免为大字段付出读取成本
    from core import scope as doc_scope

    found = {
        doc.id: doc
        for doc in (
            Doc.objects.filter(id__in=ids, deleted_at__isnull=True)
            .filter(doc_scope.filter_q(request.user))
            .select_related("platform").defer("content", "plain")
        )
    }
    docs = [found[doc_id] for doc_id in ids if doc_id in found]
    if not docs:
        return JsonResponse({"ok": False, "msg": "没有可校订的稿件"}, status=400,
                            json_dumps_params={"ensure_ascii": False})
    from core import review as review_service

    review_snapshot = review_service.load_snapshot()
    rows = []
    for index, doc in enumerate(docs, start=1):
        doc_values = _doc_values(
            doc, title_prefix_for("docform"), with_content=False,
            snapshot=review_snapshot)
        status = to_int(doc.status, 0)
        platform = platform_service.platform_for_doc(doc.platform)
        rows.append({
            "id": doc.id,
            "seq": index,
            # 标题按打印成品显示（含平台/标签前缀），便于直接改错字
            "title": doc_values["title"],
            "reporter": doc_values["reporter"],
            "gjdate": doc_values["gjdata"],
            "platform": platform["code"],
            "platform_name": platform["name"],
            "doctype_label": platform_service.doctype_label(platform),
            "status": str(status if status in (0, 1, 2) else 0),
            "tags": doc_values["tags"],
        })
    response = JsonResponse(
        {
            "ok": True,
            "rows": rows,
            "max": MAX_PROOF,
            "platforms": [
                {"code": item["code"], "label": item["label"]}
                for item in platform_service.choices(include_disabled=True)
            ],
        },
        json_dumps_params={"ensure_ascii": False},
    )
    response["Cache-Control"] = "no-store"
    return response


@require_http_methods(["GET", "POST"])
@login_required
def docform_pdf(request):
    """把填充后的文档模板转成 PDF，供浏览器内预览或直接打印（F3）。

    POST 来自「校订后打印」对话框：只把改动项压进 ``ov`` 再重定向回 GET，
    页面/PDF 的两次请求都走同一条无状态链路，不写库。
    """
    denied = _editor_guard(request)
    if denied:
        return denied

    if request.method == "POST":
        values = request.POST.getlist("ids") or [request.POST.get("ids", "")]
        context, docs = _docs_context(values, request.user)
        if not context or not docs:
            return redirect("docs_list")
        overrides = _docform_overrides_from_post(request, docs)
        params = {"ids": context["ids_csv"]}
        tpl = (request.POST.get("docx_tpl") or "").strip()
        if tpl:
            params["docx_tpl"] = tpl
        if overrides:
            try:
                params["ov"] = encode_corrections(
                    {"v": CORRECTION_VERSION, "d": overrides})
            except PayloadError as exc:
                return HttpResponse(
                    str(exc), status=413, content_type="text/plain; charset=utf-8")
        return redirect(reverse("docform_pdf") + "?" + urlencode(params))

    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _docs_context(values, request.user)
    if not context or not docs:
        return redirect("docs_list")
    try:
        overrides = _docform_overrides_from_get(request, docs)
    except PayloadError as exc:
        return HttpResponse(str(exc), status=400,
                            content_type="text/plain; charset=utf-8")
    if (request.GET.get("ov") or "").strip() and not overrides:
        return HttpResponse("校订参数与所选稿件不匹配，请重新校订后打印",
                            status=400, content_type="text/plain; charset=utf-8")

    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.pdf"
    if (request.GET.get("raw") or "").strip() == "1":
        docx_path, docx_policy = _file_template_info(request, "docx")
        context["tplname"] = _file_tpl_name("docx", _file_tpl_id(request, "docx"))
        try:
            pdf = office_pdf.convert_to_pdf(
                _docform_docx_bytes(context, docs, docx_path, docx_policy, overrides), ".docx")
        except office_pdf.PdfConversionError as exc:
            return HttpResponse(str(exc), status=503,
                                content_type="text/plain; charset=utf-8")
        return inline_pdf_response(pdf, name)
    # 承载页先加载，再由浏览器用 raw=1 取 PDF；多篇审播单不再嵌入 base64。
    raw_url = request.get_full_path()
    raw_url += ("&" if "?" in raw_url else "?") + "raw=1"
    response = pdf_stage_response(request, title=name, pdf_url=raw_url)
    response["Cache-Control"] = "no-store"
    return response


@login_required
def docform_xlsx(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _docs_context(values, request.user)
    if not context or not docs:
        return redirect("docs_list")

    template_path, reserve_policy = _file_template_info(request, "xlsx")
    context["tplname"] = _file_tpl_name("xlsx", _file_tpl_id(request, "xlsx"))
    if template_path is not None and template_path.exists():
        data = _docform_xlsx_from_template(context, docs, template_path, reserve_policy)
    else:
        data = _docform_builtin_xlsx(context, docs)
    out_fmt = (request.GET.get("fmt") or "xlsx").strip().lower()
    out_fmt = "ods" if out_fmt == "ods" else "xlsx"
    if out_fmt == "ods":
        try:
            data = office_pdf.convert_format(data, ".xlsx", "ods")
        except office_pdf.PdfConversionError as exc:
            return HttpResponse(str(exc), status=503, content_type="text/plain; charset=utf-8")
        name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.ods"
        return attachment_response(
            data, clean_filename(name, "ods", fallback="审播单.ods"), ODS_CONTENT_TYPE)
    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.xlsx"
    return xlsx_response(data, clean_filename(name, "xlsx", fallback="审播单.xlsx"))
