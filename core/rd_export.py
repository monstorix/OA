"""串联单导出：Word/文本/ZIP 多形态导出、打印页、XLSX 原生导出。

由原 rundown_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import io

import zipfile

from datetime import datetime
from pathlib import Path







from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.html import escape


from core.decorators import role_required

from core import office_pdf
from core.docx_export import html_to_docx
from core.http_utils import attachment_response, clean_filename, inline_pdf_response
from core.models import OutputTpl, Rundown, RundownTpl


from core.common import parse_date, to_int

from core.rd_common import COL_LABELS, DEFAULT_BLANK_ROWS, MAX_EXPORT, _duration_human, _editor_area_guard, _export_body_html, _export_entry_name, _export_error, _head_text, _item_rows, _parse_export_ids, _print_payload, _sign_lines, _template_for, _text_export, _xlsx_response, rundown_docx_bytes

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
    docx_tpl = None
    docx_tpl_id = to_int(request.GET.get("docx_tpl"), 0)
    if docx_tpl_id > 0:
        selected = OutputTpl.objects.filter(
            pk=docx_tpl_id, kind="rundown", fmt="docx").first()
        if selected and selected.file:
            try:
                docx_tpl = Path(selected.file.path)
            except (NotImplementedError, ValueError):
                docx_tpl = None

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

    def resolve_template(rundown: Rundown) -> dict:
        tpl_id = tpl_override or to_int(rundown.tpl_id, 0)
        if tpl_id not in template_cache:
            template_cache[tpl_id] = _template_for(tpl_id)
        return template_cache[tpl_id]

    entries = []
    for rundown in ordered:
        tpl = resolve_template(rundown)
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
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            for entry in entries:
                if fmt == "txt":
                    archive.writestr(
                        _export_entry_name(found[entry["id"]], "txt"),
                        ("\ufeff" + entry["text"]).encode("utf-8"),
                    )
                else:
                    external = rundown_docx_bytes(found[entry["id"]], path=docx_tpl)
                    archive.writestr(
                        _export_entry_name(found[entry["id"]], "docx"),
                        external or html_to_docx(entry["head"], entry["body"]),
                    )
        return attachment_response(
            stream.getvalue(),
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
        external = rundown_docx_bytes(ordered[0], path=docx_tpl)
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

@role_required()
def rd_print(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    tpl_req = to_int(request.GET.get("tpl"), 0)
    tpl = _template_for(tpl_req or rundown.tpl_id)
    blank_rows = to_int(request.GET.get("blank"), 8)
    blank_rows = min(max(blank_rows, 0), 20)
    rows, print_rows, blank_cells, total_seconds, bad = _print_payload(rundown, tpl, blank_rows)
    head_line = _head_text(tpl, rundown)
    templates = [
        {"id": t.id, "name": t.name or ""}
        for t in RundownTpl.objects.order_by("id")
    ]
    return render(
        request,
        "rundown/print.html",
        {
            "rd": rundown,
            "rd_date": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
            "tpl": tpl,
            "templates": templates,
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
            "ed_data": {
                "rd": rundown.id,
                "cols": tpl["cols"],
                "ids": [row["id"] for row in rows],
            },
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
    data = rundown_docx_bytes(rundown, use_builtin=True)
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
    return _xlsx_response(rundown, tpl)
