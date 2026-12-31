"""通用 HTTP 响应：附件下载、文件名净化、docx/xlsx/zip 产物。

此前这套 `Content-Disposition` 拼装在 5 个模块里各写了一遍，且细节并不一致
（ASCII 回退名有的写 `export.docx`、有的写 `docform.html`、score 干脆只有中文名）。
统一到本模块后：中文名走 RFC 5987 `filename*=`，同时保留 ASCII 回退名。

批量 id 的解析放在 `core.common.parse_ids`（与请求无关，属纯函数）。
"""

from __future__ import annotations

import base64
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote

from django.http import FileResponse, HttpResponse
from django.shortcuts import render

from core.common import SAFE_FILENAME

DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ODT_CONTENT_TYPE = "application/vnd.oasis.opendocument.text"
ODS_CONTENT_TYPE = "application/vnd.oasis.opendocument.spreadsheet"
ZIP_CONTENT_TYPE = "application/zip"
PDF_CONTENT_TYPE = "application/pdf"

def clean_filename(title: str, ext: str, *, prefix: str | int | None = None,
                   used: set[str] | None = None, fallback: str = "未命名稿件") -> str:
    """生成安全文件名 `[prefix_]标题.ext`；传入 used 集合时自动去重（`_2`、`_3`…）。"""
    base = SAFE_FILENAME.sub("_", title or "").strip("_")[:80] or fallback
    if prefix not in (None, ""):
        base = "%s_%s" % (prefix, base)
    ext = (ext or "").lstrip(".")
    name = "%s.%s" % (base, ext) if ext else base
    if used is None:
        return name
    counter = 2
    while name in used:
        name = "%s_%d.%s" % (base, counter, ext) if ext else "%s_%d" % (base, counter)
        counter += 1
    used.add(name)
    return name

def set_attachment(response: HttpResponse, filename: str) -> HttpResponse:
    """就地把已有响应标成附件下载（内容已渲染/流式写入时用）。

    统一 Cache-Control: no-store（v1/docexport.asp 的经验）：正文导出含敏感内容，
    必须防止中间层/浏览器缓存陈旧正文或越权缓存。
    """
    suffix = Path(filename).suffix or ".dat"
    response["Content-Disposition"] = (
        "attachment; filename=\"export%s\"; filename*=UTF-8''%s" % (suffix, quote(filename))
    )
    response["Cache-Control"] = "no-store"
    return response

def attachment_response(data, filename: str, content_type: str = "application/octet-stream") -> HttpResponse:
    """附件下载响应：ASCII 回退名 + RFC 5987 的 UTF-8 名。"""
    return set_attachment(HttpResponse(data, content_type=content_type), filename)

def docx_response(data, filename: str) -> HttpResponse:
    return attachment_response(data, filename, DOCX_CONTENT_TYPE)

def xlsx_response(data, filename: str) -> HttpResponse:
    return attachment_response(data, filename, XLSX_CONTENT_TYPE)

def zip_response(entries, filename: str) -> FileResponse:
    """把 `[(zip 内文件名, bytes), ...]` 打成 zip 并流式返回。

    entries 可以是生成器；zip 先写入 SpooledTemporaryFile（超过阈值自动落盘），
    避免在内存里同时保留各条目与整份 zip 的多个副本。
    """
    bundle_file = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    try:
        with zipfile.ZipFile(bundle_file, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as bundle:
            for entry_name, payload in entries:
                bundle.writestr(entry_name, payload)
        bundle_file.seek(0)
    except Exception:
        bundle_file.close()
        raise
    response = FileResponse(bundle_file, content_type=ZIP_CONTENT_TYPE)
    return set_attachment(response, filename)

def inline_pdf_response(data, filename: str) -> HttpResponse:
    """浏览器内预览/打印：inline 展示 PDF，且不缓存。"""
    response = HttpResponse(data, content_type=PDF_CONTENT_TYPE)
    response["Content-Disposition"] = (
        "inline; filename=\"preview.pdf\"; filename*=UTF-8''%s" % quote(filename)
    )
    response["Cache-Control"] = "no-store"
    return response


def pdf_stage_response(request, data: bytes | None = None, *, title: str,
                       pdf_url: str = "") -> HttpResponse:
    """PDF.js 承载页：渲染完成后自动调起打印。

    内置 PDF 查看器不暴露 ``print()``，直接返回 PDF 只能让用户再点一次；
    本页用 PDF.js 把每页画到 canvas，再调 ``window.print()`` 恢复“打开即打印”。
    ``?raw=1`` 保留直接返回 PDF 的出口。

    ``data`` 适合单份小 PDF；合并导出可能几十页，改用 ``pdf_url`` 让浏览器
    再取一次，避免把整份 PDF 以 base64 塞进 HTML。
    """
    raw_url = pdf_url or (
        request.get_full_path()
        + ("&" if "?" in request.get_full_path() else "?") + "raw=1"
    )
    return render(request, "output/doc_print_stage.html", {
        "title": title,
        "pdf_b64": base64.b64encode(data).decode("ascii") if data else "",
        "pdf_url": "" if data else raw_url,
        "raw_url": raw_url,
    })
