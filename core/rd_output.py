"""串联单输出：打印页、Word / 文本 / ZIP 批量导出、PDF 与 XLSX。

与排单（rd_list / rd_edit）解耦：排单只依赖 `core.rd_common` 的域数据；
本模块才依赖 DOCX / XLSX 填充、PDF 转换与归档等公共输出能力。
"""

from __future__ import annotations

import io
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlencode

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from core import columns as column_service
from core import office_pdf
from core.common import SAFE_FILENAME, parse_date, to_int
from core.print_corrections import (
    VERSION as CORRECTION_VERSION,
    PayloadError,
    decode as decode_corrections,
    encode as encode_corrections,
    rundown_overrides,
)
from core.forms import RundownOverridesForm
from core.http_utils import (
    DOCX_CONTENT_TYPE,
    ODS_CONTENT_TYPE,
    ODT_CONTENT_TYPE,
    XLSX_CONTENT_TYPE,
    attachment_response,
    inline_pdf_response,
    pdf_stage_response,
)
from core.models import Rundown
from core.output import html as html_layout
from core.output.docx import DocxTemplateError, build_builtin_docx
from core.output.merge import merge_docx
from core.output.packaging import ArchiveEntry, zip_entries
from core.output.pipeline import render_docx, render_xlsx_table
from core.output.sources import Source
from core.output.templates import RESERVE_KEEP, norm_reserve_policy
from core.output.xml_text import xml_text
from core.rd_projection import build_items, build_source
from core import rd_snapshots
from core.rd_templates import resolve_for, resolve_for_snapshot, text_patterns_for_rundown
from core.rd_common import (
    COL_LABELS,
    PRINT_EXTRA_KEYS,
    _duration_human,
    _duration_sum,
    _head_text,
    _item_rows,
    _parse_export_ids,
    _view_guard,
)
from core.siteconfig import site_name

logger = logging.getLogger("oa.templates")

MAX_EXPORT = 50


def rundown_docx_bytes(rd: Rundown, rows: list[dict] | None = None,
                       use_builtin: bool = False,
                       path: Path | None = None,
                       reserve_policy: str = RESERVE_KEEP,
                       overrides: dict | None = None,
                       snapshot=None) -> bytes | None:
    """用外部 DOCX 模板填充串联单；未上传时按 ``use_builtin`` 回退内置版式。

    ``path`` 可由批量导出传入指定模板；为 None 时读取默认模板与预留行策略。
    ``overrides`` 是打印校订层（抬头 ``h`` + 条目 ``i``），只影响本次渲染；
    标题前缀、时长格式、来源兜底等由 ``core.rd_projection`` 统一计算。
    传入 ``snapshot`` 时直接渲染冻结的投影数据，忽略当前业务改动与校订。
    """
    if snapshot is not None:
        if path is None:
            path, reserve_policy = resolve_for_snapshot(rd, snapshot, "docx")
        source = rd_snapshots.snapshot_source(snapshot)
    else:
        if path is None:
            path, reserve_policy = resolve_for(rd, "docx")
        source = build_source(rd, rows, overrides=overrides)
    reserve_policy = norm_reserve_policy(reserve_policy)
    if path is None and not use_builtin:
        return None
    try:
        template_bytes = path.read_bytes() if path is not None and path.exists() else build_builtin_docx("rundown")
        return render_docx(source, template_bytes, reserve_policy)
    except (DocxTemplateError, OSError):
        logger.warning("串联单文档模板不可用，回退内置版式", exc_info=True)
        return None


def _text_export(rd: Rundown, rows: list[dict], snapshot=None) -> str:
    """按内置 txthead/txtitem 令牌合成纯文本（标题/时长走投影口径）。"""
    source = rd_snapshots.snapshot_source(snapshot) if snapshot is not None else build_source(rd, rows)
    head = source.header
    item_rows = [
        {
            "{seq}": item.get("{i_seq}", ""),
            "{title}": item.get("{i_title}", ""),
            "{colname}": item.get("{i_colname}", ""),
            "{dur}": item.get("{i_duration}", ""),
            "{remark}": item.get("{i_remark}", ""),
        }
        for item in source.items
    ]
    head_pattern, item_pattern = text_patterns_for_rundown(rd)
    return html_layout.text_document(
        head_pattern=head_pattern,
        item_pattern=item_pattern,
        head_values={
            "{sitename}": head.get("{sitename}", ""),
            "{colname}": head.get("{col}", ""),
            "{date}": head.get("{date}", ""),
            "{duration}": head.get("{totdur}", ""),
            "{title}": head.get("{title}", ""),
        },
        item_rows=item_rows,
    )


def _export_entry_name(rd: Rundown, ext: str) -> str:
    base = (
        f"{rd.rdate.strftime('%Y-%m-%d')}_{rd.title or ''}"
        if rd.rdate
        else (rd.title or "节目单")
    )
    safe = SAFE_FILENAME.sub("_", base).strip("_") or "节目单"
    return f"{safe}({rd.id}).{ext}"


def _export_error(message: str) -> JsonResponse:
    return JsonResponse(
        {"ok": False, "msg": message},
        status=400,
        json_dumps_params={"ensure_ascii": False},
    )


def _fill_xlsx_template(rundown: Rundown, path: Path,
                        reserve_policy: str = RESERVE_KEEP, source=None) -> bytes:
    """业务适配器：准备串联单头部/条目值，填充交给公共输出模块。"""
    if source is None:
        source = build_source(rundown)
    header = {
        key: source.header.get(key, "")
        for key in ("{sitename}", "{date}", "{title}", "{col}", "{totdur}")
    }
    return render_xlsx_table(
        Source("rundown", header, source.items), path, reserve_policy)


def _xlsx_download(rundown: Rundown, data: bytes, fmt: str = "xlsx") -> HttpResponse:
    fmt = fmt if fmt in ("xlsx", "ods") else "xlsx"
    if fmt == "ods":
        try:
            data = office_pdf.convert_format(data, ".xlsx", "ods")
        except office_pdf.PdfConversionError as exc:
            return HttpResponse(str(exc), status=503,
                                content_type="text/plain; charset=utf-8")
    filename = f"节目单_{rundown.rdate.strftime('%Y-%m-%d') if rundown.rdate else ''}_{rundown.title or ''}.{fmt}"
    filename = SAFE_FILENAME.sub("_", filename).strip("_") or ("节目单." + fmt)
    response = HttpResponse(
        data,
        content_type=XLSX_CONTENT_TYPE if fmt == "xlsx" else ODS_CONTENT_TYPE,
    )
    response["Content-Disposition"] = (
        f"attachment; filename=\"rundown.{fmt}\"; filename*=UTF-8''{quote(filename)}"
    )
    return response


def _xlsx_response(rundown: Rundown, xlsx_tpl_id: int = 0, fmt: str = "xlsx",
                   snapshot=None) -> HttpResponse:
    source = rd_snapshots.snapshot_source(snapshot) if snapshot is not None else None
    if snapshot is not None:
        path, reserve_policy = resolve_for_snapshot(rundown, snapshot, "xlsx", xlsx_tpl_id)
    else:
        path, reserve_policy = resolve_for(rundown, "xlsx", xlsx_tpl_id)
    if path is not None and path.exists():
        try:
            return _xlsx_download(
                rundown,
                _fill_xlsx_template(rundown, path, reserve_policy, source=source),
                fmt)
        except Exception:  # noqa: BLE001 —— 模板损坏时回退内置版式
            pass
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    if source is not None:
        items = source.items
        total_text = source.header.get("{totdur}", "")
    else:
        rows = _item_rows(rundown)
        items = build_items(rundown, rows)
        total_seconds, _bad = _duration_sum(rows)
        total_text = _duration_human(total_seconds)
    # 内置表格是打印/导出成品，仍保留来源与备注列（编排主表不再展示）
    columns = ["colname", "title", "reporter", "duration", *PRINT_EXTRA_KEYS]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "节目单"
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
    subline += f"　总时长：{total_text}"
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

    token_keys = {
        "seq": "{i_seq}",
        "colname": "{i_colname}",
        "title": "{i_title}",
        "reporter": "{i_reporter}",
        "duration": "{i_duration}",
        "source": "{i_source}",
        "remark": "{i_remark}",
    }
    for row_index, item in enumerate(items, start=header_row + 1):
        for col_index, key in enumerate(columns, start=1):
            if key == "seq":
                value = row_index - header_row
            else:
                value = item.get(token_keys.get(key, ""), "")
                if isinstance(value, str):
                    value = xml_text(value)
            cell = sheet.cell(row=row_index, column=col_index, value=value)
            cell.font = Font(name="宋体", size=11)
            cell.border = border
            cell.alignment = center if key in ("seq", "duration") else left

    sign_row = header_row + len(items) + 1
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

    return _xlsx_download(rundown, data, fmt)


@login_required
def rd_export(request):
    """串联单导出：勾选（ids）或当前筛选 → 单份文档 / 多份 ZIP。

    默认 DOCX；``fmt=odt`` 时经 LibreOffice 转为开放文档。批量导出只负责
    模板文档文件；纯文本仅作为单份“复制节目单”使用。
    """
    denied = _view_guard(request)
    if denied:
        return denied

    # 显式 docx_tpl 是“整批强制模板”；不传时每份串联单按自己的方案解析。
    forced_tpl = to_int(request.GET.get("docx_tpl"), 0)

    from_raw = (request.GET.get("from") or "").strip()
    to_raw = (request.GET.get("to") or "").strip()
    col_filter = (request.GET.get("col") or "").strip()
    kw_filter = (request.GET.get("kw") or "").strip()
    filter_mode = (
        (request.GET.get("filtered") or "").strip() == "1"
        or bool(from_raw or to_raw or col_filter or kw_filter)
    )
    if filter_mode:
        start = parse_date(from_raw) if from_raw else None
        end = parse_date(to_raw) if to_raw else None
        if (from_raw and start is None) or (to_raw and end is None):
            return _export_error("日期无效")
        queryset = Rundown.objects.all()
        if start is not None:
            queryset = queryset.filter(rdate__gte=start)
        if end is not None:
            queryset = queryset.filter(rdate__lte=end)
        if col_filter:
            queryset = queryset.filter(column_service.rundown_column_q(col_filter))
        if kw_filter:
            queryset = queryset.filter(
                Q(title__icontains=kw_filter)
                | Q(colname__icontains=kw_filter)
                | Q(creator_name__icontains=kw_filter)
            )
        ids = list(
            queryset.order_by("rdate", "id").values_list("id", flat=True)[: MAX_EXPORT + 1]
        )
        if not ids:
            return _export_error("当前筛选条件没有节目单")
        if len(ids) > MAX_EXPORT:
            return _export_error(
                f"当前筛选超过 {MAX_EXPORT} 份，请缩小日期范围或指定栏目")
    else:
        ids = _parse_export_ids(request.GET.get("ids"))
        if not ids:
            return _export_error("未选择节目单")
        if len(ids) > MAX_EXPORT:
            return _export_error(f"一次最多导出 {MAX_EXPORT} 份节目单")

    found = {rundown.id: rundown for rundown in Rundown.objects.filter(pk__in=ids)}
    ordered = [found[rd_id] for rd_id in ids if rd_id in found]
    if not ordered:
        return _export_error("没有符合条件的节目单")

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    out_fmt = (request.GET.get("fmt") or "docx").strip().lower()
    if out_fmt not in ("docx", "odt", "pdf"):
        out_fmt = "docx"
    merge = (request.GET.get("merge") or "").strip() == "1" or out_fmt == "pdf"
    snapshot_raw = (request.GET.get("snapshot") or "").strip()

    datas = []
    for rundown in ordered:
        snapshot = (
            rd_snapshots.resolve_snapshot(rundown, snapshot_raw)
            if snapshot_raw else None
        )
        if snapshot_raw and snapshot_raw != "latest" and snapshot is None:
            return _export_error("历史版本不存在或不属于所选节目单")
        if snapshot is not None:
            path, policy = resolve_for_snapshot(rundown, snapshot, "docx", forced_tpl)
        else:
            path, policy = resolve_for(rundown, "docx", forced_tpl)
        data = rundown_docx_bytes(
            rundown, use_builtin=True, path=path, reserve_policy=policy,
            snapshot=snapshot)
        if data is None:
            return _export_error("节目单文档模板不可用")
        datas.append(data)

    def _merged_name() -> str:
        return f"节目单合并_{stamp}_{len(ordered)}份.{out_fmt}"

    def _pdf_response(data: bytes):
        try:
            pdf = office_pdf.convert_to_pdf(data, ".docx")
        except office_pdf.PdfConversionError as exc:
            return _export_error(str(exc))
        name = _merged_name()
        if (request.GET.get("raw") or "").strip() == "1":
            return inline_pdf_response(pdf, name)
        raw_url = request.get_full_path()
        raw_url += ("&" if "?" in raw_url else "?") + "raw=1"
        return pdf_stage_response(request, title=name, pdf_url=raw_url)

    if merge:
        try:
            merged = merge_docx(datas)
        except Exception:  # noqa: BLE001 —— 损坏的模板产物不应 500
            return _export_error("节目单文档合并失败")
        if out_fmt == "pdf":
            return _pdf_response(merged)
        if out_fmt == "odt":
            try:
                merged = office_pdf.convert_format(merged, ".docx", "odt")
            except office_pdf.PdfConversionError as exc:
                return _export_error(str(exc))
            return attachment_response(merged, _merged_name(), ODT_CONTENT_TYPE)
        return attachment_response(merged, _merged_name(), DOCX_CONTENT_TYPE)

    if len(ordered) == 1:
        rundown = ordered[0]
        data = datas[0]
        if out_fmt == "odt":
            try:
                data = office_pdf.convert_format(data, ".docx", "odt")
            except office_pdf.PdfConversionError as exc:
                return _export_error(str(exc))
            return attachment_response(
                data, _export_entry_name(rundown, "odt"), ODT_CONTENT_TYPE)
        return attachment_response(
            data, _export_entry_name(rundown, "docx"), DOCX_CONTENT_TYPE)

    if out_fmt == "odt":
        try:
            datas = office_pdf.convert_many(
                [(data, ".docx") for data in datas], "odt")
        except office_pdf.PdfConversionError as exc:
            return _export_error(str(exc))
    archive_entries = [
        ArchiveEntry(_export_entry_name(rundown, out_fmt), data)
        for rundown, data in zip(ordered, datas)
    ]
    return attachment_response(
        zip_entries(archive_entries),
        f"节目单导出_{stamp}_{len(ordered)}份_{out_fmt}.zip",
        "application/zip",
    )


@login_required
def rd_text(request, rd_id: int):
    """复制节目单：返回纯文本，供主编粘贴到聊天软件。"""
    denied = _view_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return JsonResponse({"ok": False, "msg": "节目单不存在"}, status=404)
    snap_raw = (request.GET.get("snapshot") or "").strip()
    snapshot = rd_snapshots.resolve_snapshot(rundown, snap_raw) if snap_raw else None
    if snap_raw and snapshot is None:
        return JsonResponse({"ok": False, "msg": "历史版本不存在"}, status=404)
    response = JsonResponse(
        {
            "ok": True,
            "title": rundown.title or "",
            "text": _text_export(rundown, _item_rows(rundown), snapshot=snapshot),
        },
        json_dumps_params={"ensure_ascii": False},
    )
    response["Cache-Control"] = "no-store"
    return response


@login_required
def rd_print(request, rd_id: int):
    """打印入口：直接进入 PDF.js 承载页，不再经过中间预览页。"""
    denied = _view_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    url = reverse("rd_pdf", args=[rd_id])
    tpl = (request.GET.get("docx_tpl") or "").strip()
    if tpl:
        url += "?" + urlencode({"docx_tpl": tpl})
    return redirect(url)


def _rundown_overrides_from_post(request, rundown: Rundown, rows: list[dict]) -> dict:
    """把编排页当前输入（``rn_*`` / ``md_*``）与库值比较，只保留真正改动。"""
    return RundownOverridesForm(request.POST, rundown=rundown, rows=rows).build()


@require_http_methods(["GET", "POST"])
@login_required
def rd_pdf(request, rd_id: int):
    """把填充后的文档模板转成 PDF，供浏览器内预览或直接打印（F3）。

    POST 来自编排页「打印 PDF」：把页面上尚未保存的修改（与库值比较后
    只保留差异）压进 ``ov`` 再重定向回 GET。校订只影响本次打印，不写库。
    """
    denied = _view_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    stamp = rundown.rdate.strftime("%Y%m%d") if rundown.rdate else datetime.now().strftime("%Y%m%d")
    name = f"节目单_{stamp}_{rundown.title or '未命名'}.pdf"

    if request.method == "POST":
        corrections = _rundown_overrides_from_post(request, rundown, _item_rows(rundown))
        params = {}
        if corrections["h"] or corrections["i"]:
            try:
                params["ov"] = encode_corrections({
                    "v": CORRECTION_VERSION,
                    "h": corrections["h"],
                    "i": corrections["i"],
                })
            except PayloadError as exc:
                return HttpResponse(str(exc), status=413,
                                    content_type="text/plain; charset=utf-8")
        tpl = (request.POST.get("docx_tpl") or "").strip()
        if tpl:
            params["docx_tpl"] = tpl
        url = reverse("rd_pdf", args=[rd_id])
        return redirect(url + ("?" + urlencode(params) if params else ""))

    rows = _item_rows(rundown)
    snap_raw = (request.GET.get("snapshot") or "").strip()
    snapshot = rd_snapshots.resolve_snapshot(rundown, snap_raw) if snap_raw else None
    if snap_raw and snapshot is None:
        return HttpResponse(
            "历史版本不存在", status=404, content_type="text/plain; charset=utf-8"
        )
    corrections = {}
    ov_raw = (request.GET.get("ov") or "").strip()
    if ov_raw:
        try:
            head, items = rundown_overrides(
                decode_corrections(ov_raw), [row["id"] for row in rows])
        except PayloadError as exc:
            return HttpResponse(str(exc), status=400,
                                content_type="text/plain; charset=utf-8")
        if not head and not items:
            return HttpResponse("校订参数与节目单不匹配，请重新校订后打印",
                                status=400, content_type="text/plain; charset=utf-8")
        corrections = {"h": head, "i": items}
        if head.get("title"):
            # 抬头标题被临时改过时，承载页/文件名也跟随，避免「标题对不上」
            name = f"节目单_{stamp}_{head['title']}.pdf"

    if (request.GET.get("raw") or "").strip() == "1":
        docx_tpl_id = to_int(request.GET.get("docx_tpl"), 0)
        if snapshot is not None:
            path, policy = resolve_for_snapshot(rundown, snapshot, "docx", docx_tpl_id)
        else:
            path, policy = resolve_for(rundown, "docx", docx_tpl_id)
        data = rundown_docx_bytes(
            rundown, rows=rows, use_builtin=True, path=path, reserve_policy=policy,
            overrides=None if snapshot is not None else corrections,
            snapshot=snapshot)
        if data is None:
            return HttpResponse("节目单文档模板不可用", status=503,
                                content_type="text/plain; charset=utf-8")
        try:
            pdf = office_pdf.convert_to_pdf(data, ".docx")
        except office_pdf.PdfConversionError as exc:
            return HttpResponse(str(exc), status=503,
                                content_type="text/plain; charset=utf-8")
        return inline_pdf_response(pdf, name)
    # 承载页先加载，再由浏览器用 raw=1 取 PDF，避免大文档塞进 HTML。
    raw_url = request.get_full_path()
    raw_url += ("&" if "?" in raw_url else "?") + "raw=1"
    response = pdf_stage_response(request, title=name, pdf_url=raw_url)
    response["Cache-Control"] = "no-store"
    return response


@login_required
def rd_xlsx(request, rd_id: int):
    denied = _view_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    fmt = (request.GET.get("fmt") or "xlsx").strip().lower()
    snap_raw = (request.GET.get("snapshot") or "").strip()
    snapshot = rd_snapshots.resolve_snapshot(rundown, snap_raw) if snap_raw else None
    if snap_raw and snapshot is None:
        return HttpResponse(
            "历史版本不存在", status=404, content_type="text/plain; charset=utf-8"
        )
    return _xlsx_response(
        rundown, to_int(request.GET.get("xlsx_tpl"), 0), fmt, snapshot=snapshot
    )
