"""稿件导出：单篇 docx、批量打包 zip。

由原 docs_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import base64
import logging
import os
import re
import time

from datetime import datetime

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.urls import reverse

from django.views.decorators.http import require_POST, require_http_methods

from core.decorators import require_perm

from core.doclist import collaborator_map, tag_map
from core.doclist import fmt_datetime as _fmt_datetime
from core.doclist import fmt_play_date as _fmt_play_date

from core.docx_export import html_to_docx
from core import htmlsan, office_pdf, scope
from core.http_utils import (
    DOCX_CONTENT_TYPE,
    ODT_CONTENT_TYPE,
    attachment_response,
    clean_filename,
    inline_pdf_response,
    pdf_stage_response,
    zip_response,
)
from core.models import Doc, OAUser
from core.output import assemble
from core.output.docx import DocxTemplateError, build_builtin_docx
from core.output.merge import merge_docx
from core.output.pipeline import render_docx
from core.output.sources import Source
from core.formtypes import source_kinds
from core.output.templates import resolve_template_info_for
from core.semantic_rules import strip_leading_title_html
from core.siteconfig import site_name
from core import platforms as platform_service

from core.common import parse_ids, to_int

logger = logging.getLogger("oa.templates")

_REVDIFF_CLEAN = re.compile(r"[^\t\x1e\x1f\x20-\uffff]")
_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_MAX_POST_BODY_CHARS = 2_000_000
_BATCH_MAX_TOTAL_BYTES = 200 * 1024 * 1024
_BATCH_MAX_SECONDS = 90


def _post_body_too_large(body: str) -> bool:
    return len(body or "") > _MAX_POST_BODY_CHARS


def _setting_positive_int(name: str, default: int) -> int:
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(1, value)


@require_POST
@login_required
def doc_export_docx(request):
    """单篇稿件导出为原生 .docx。

    以**提交的标题与正文**为准，因此未保存的草稿也能导出（与旧站行为一致）。
    """
    denied = require_perm(request, "docs.export")
    if denied:
        return denied
    title = (request.POST.get("DocTitle") or "").strip() or "未命名稿件"
    content = request.POST.get("EditorContent") or ""
    if _post_body_too_large(content):
        return HttpResponse("正文过长，无法导出", status=413,
                            content_type="text/plain; charset=utf-8")
    data = html_to_docx(title, content, typography="standard")
    out_fmt = (request.POST.get("fmt") or "docx").strip().lower()
    out_fmt = "odt" if out_fmt == "odt" else "docx"
    if out_fmt == "odt":
        try:
            data = office_pdf.convert_format(data, ".docx", "odt")
        except office_pdf.PdfConversionError as exc:
            return HttpResponse(str(exc), status=503, content_type="text/plain; charset=utf-8")
    return attachment_response(
        data, clean_filename(title, out_fmt),
        ODT_CONTENT_TYPE if out_fmt == "odt" else DOCX_CONTENT_TYPE)

def _saved_doc_print_header(doc: Doc, title: str) -> dict[str, str]:
    """已保存稿件的模板令牌；标题以调用方传入的当前标题为准。"""
    users = {}
    if doc.reporter_id:
        name = OAUser.objects.filter(pk=doc.reporter_id).values_list(
            "username", flat=True).first()
        if name:
            users[doc.reporter_id] = name
    header = _doc_tokens(doc, users)
    meta = {
        "title": title,
        "reporter": header["{reporter}"],
        "gjdate": header["{gjdate}"],
        "subdate": header["{subdate}"],
        "doctype": header["{doctype}"],
        "type": header["{type}"],
        "tags": header["{tags}"],
        "status": header["{status}"],
        "docid": header["{docid}"],
    }
    header.update(assemble.doc_alias_tokens(
        meta, site=header["{sitename}"], generated=header["{generated_at}"]))
    header["{title}"] = title
    header["{doc_title}"] = title
    return header


def _new_doc_print_header(title: str, reporter: str, doc_type: str,
                          tags: str) -> dict[str, str]:
    """新建未保存稿件的模板令牌：只填编辑器当前能提供的信息。"""
    platform = (
        platform_service.resolve_platform(doc_type)
        if (doc_type or "").strip()
        else platform_service.default_platform()
    ) or platform_service.default_platform()
    type_name = platform["name"]
    doctype = platform_service.doctype_label(platform)
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    header = {
        "{sitename}": site_name(),
        "{title}": title,
        "{reporter}": reporter,
        "{gjdate}": "",
        "{date}": "",
        "{subdate}": "",
        "{doctype}": doctype,
        "{type}": type_name,
        "{tags}": tags,
        "{status}": "新稿",
        "{docid}": "",
        "{generated_at}": generated,
    }
    header.update({
        "{doc_sitename}": header["{sitename}"],
        "{doc_title}": title,
        "{doc_reporter}": reporter,
        "{doc_gjdate}": "",
        "{doc_date}": "",
        "{doc_subdate}": "",
        "{doc_doctype}": doctype,
        "{doc_type}": type_name,
        "{doc_tags}": tags,
        "{doc_status}": "新稿",
        "{doc_id}": "",
        "{doc_generated_at}": generated,
    })
    return header


def _review_text(doc: Doc, header: dict[str, str]) -> str:
    name = OAUser.objects.filter(pk=doc.modifier_id).values_list(
        "username", flat=True).first() if doc.modifier_id else ""
    when = _fmt_datetime(doc.modtime) if doc.modtime else ""
    text = " ".join(part for part in (name, when) if part).strip()
    return text or header["{status}"]


@require_http_methods(["GET", "POST"])
@login_required
def doc_print(request, doc_id: int = 0):
    """单篇稿件打印：文档模板 → PDF；无 PDF 时回退网页稿纸。

    GET 打印已保存稿件；POST 可带编辑器当前标题/正文，未保存也能打印。
    """
    denied = require_perm(request, "docs.export")
    if denied:
        return denied
    user = request.user
    posted = request.method == "POST"
    if not doc_id and posted:
        doc_id = to_int(request.POST.get("doc_id"), 0)
    doc = None
    if doc_id:
        doc = Doc.objects.filter(pk=doc_id, deleted_at__isnull=True).select_related("platform").first()
        if doc is None:
            return HttpResponse(
                "稿件不存在", status=404, content_type="text/plain; charset=utf-8")
        if not scope.can_read(user, doc):
            return HttpResponse(
                "无权打印该稿件", status=403, content_type="text/plain; charset=utf-8")
    elif not posted:
        return HttpResponseBadRequest("缺少稿件标识")

    if posted:
        title = (request.POST.get("DocTitle") or "").strip()
        body = request.POST.get("EditorContent") or ""
        if _post_body_too_large(body):
            return HttpResponse("正文过长，无法打印", status=413,
                                content_type="text/plain; charset=utf-8")
    else:
        title = ""
        body = doc.content or ""
    title = title or (doc.title if doc is not None else "") or "未命名稿件"
    body = htmlsan.clean(body)

    if doc is not None:
        header = _saved_doc_print_header(doc, title)
        head = {
            "doctype": header["{doctype}"],
            "title": title,
            "reporter": header["{reporter}"],
            "subdate": header["{subdate}"],
            "review": _review_text(doc, header),
            "tags": header["{tags}"],
        }
        rd_items, rd_summary = assemble.related_rundown_map([doc.id])
        header.update(rd_summary.get(doc.id, {}))
        items = rd_items.get(doc.id, [])
    else:
        reporter = (request.POST.get("reporter") or user.username or "").strip()
        doc_type = request.POST.get("doc_type") or ""
        tags = (request.POST.get("tags") or "").strip()
        header = _new_doc_print_header(title, reporter, doc_type, tags)
        head = {
            "doctype": header["{doctype}"],
            "title": title,
            "reporter": reporter,
            "subdate": "",
            "review": "未审",
            "tags": tags,
        }
        items = []

    template_path, policy = resolve_template_info_for(source_kinds("doc"), "docx")
    custom_template = template_path is not None and template_path.exists()
    raw = (request.GET.get("raw") or request.POST.get("raw")) == "1"

    template_data = None
    if custom_template:
        try:
            template_data = template_path.read_bytes()
        except OSError:
            template_data = None
    notice = ""
    if template_data is None:
        template_data = build_builtin_docx("doc")
        notice = "未找到自定义稿件模板，使用系统内置稿纸。"
    try:
        docx = render_docx(Source("doc", header, items, body), template_data, policy)
    except DocxTemplateError:
        docx = render_docx(
            Source("doc", header, items, body), build_builtin_docx("doc"), policy)
        notice = "稿件模板不可用，已回退系统内置稿纸。"

    if office_pdf.available():
        try:
            pdf = office_pdf.convert_to_pdf(docx, ".docx")
            if raw:
                return inline_pdf_response(
                    pdf, clean_filename(title, "pdf", fallback="稿件.pdf"))
            # 用 PDF.js 把 PDF 画成页面后再调 window.print()：
            # 内置 PDF 查看器不暴露 print()，Chrome 115+ 也限制 iframe 打印，
            # 所以由本站页面承载 PDF 才能恢复“打开即弹打印”的体验。
            return render(request, "output/doc_print_stage.html", {
                "title": title,
                "pdf_b64": base64.b64encode(pdf).decode("ascii"),
                "raw_url": (
                    reverse("docs_print_doc", args=[doc.id]) + "?raw=1"
                    if doc is not None else ""
                ),
            })
        except office_pdf.PdfConversionError as exc:
            logger.warning(
                "稿件 PDF 转换失败，回退网页稿纸：doc=%s path=%s error=%s",
                doc.id if doc is not None else "-", request.path, exc)
            notice = "PDF 转换失败，使用网页稿纸。"
    else:
        logger.warning(
            "稿件 PDF 转换不可用，回退网页稿纸：doc=%s path=%s binary=%r PATH=%r",
            doc.id if doc is not None else "-", request.path,
            office_pdf._binary(), os.environ.get("PATH"))
        notice = notice or "未安装 PDF 转换，使用网页稿纸。"

    if raw:
        return HttpResponse(
            notice, status=503, content_type="text/plain; charset=utf-8")
    return render(request, "output/doc_print_fallback.html", {
        "title": title,
        "head": head,
        # 网页稿纸头部已有标题；正文再显示一次会让标题重复。
        "body": strip_leading_title_html(body, title),
        "notice": notice,
    })


@login_required
def doc_batch_download(request):
    denied = require_perm(request, "docs.export")
    if denied:
        return denied
    ids = parse_ids(request.GET)
    if not ids:
        return HttpResponseBadRequest("未选择稿件")
    if len(ids) > 100:
        return HttpResponseBadRequest("一次最多打包 100 篇稿件")
    user = request.user
    queryset = (Doc.objects.filter(id__in=ids, deleted_at__isnull=True)
                .select_related("platform").filter(scope.filter_q(user)))
    found = {doc.id: doc for doc in queryset}
    docs = [found[doc_id] for doc_id in ids if doc_id in found]
    if not docs:
        return HttpResponseBadRequest("没有可下载的稿件")

    users = dict(
        OAUser.objects.filter(id__in=[d.reporter_id for d in docs if d.reporter_id]).values_list("id", "username")
    )
    template_path, reserve_policy = resolve_template_info_for(source_kinds("doc"), "docx")
    template_data = None
    if template_path is not None and template_path.exists():
        try:
            template_data = template_path.read_bytes()
        except OSError:
            logger.warning("稿件 DOCX 模板读取失败，回退无稿头导出", exc_info=True)

    out_fmt = (request.GET.get("fmt") or "docx").strip().lower()
    if out_fmt not in ("docx", "odt", "pdf"):
        out_fmt = "docx"
    merge = (request.GET.get("merge") or "").strip() == "1" or out_fmt == "pdf"
    rd_items, rd_summary = assemble.related_rundown_map([doc.id for doc in docs])
    from core import review as review_service

    review_snapshot = review_service.load_snapshot()
    started = time.monotonic()
    max_bytes = _setting_positive_int(
        "DOC_EXPORT_BATCH_MAX_BYTES", _BATCH_MAX_TOTAL_BYTES
    )
    max_seconds = _setting_positive_int(
        "DOC_EXPORT_BATCH_TIMEOUT", _BATCH_MAX_SECONDS
    )
    datas: list[bytes] = []
    total_bytes = 0
    for doc in docs:
        if time.monotonic() - started > max_seconds:
            return HttpResponse("导出耗时过长，请减少选择篇数后重试", status=503,
                                content_type="text/plain; charset=utf-8")
        body = htmlsan.clean(doc.content or "")
        title = doc.title or "未命名稿件"
        header = _doc_tokens(doc, users, review_snapshot)
        meta = {
            "title": header["{title}"], "reporter": header["{reporter}"],
            "gjdate": header["{gjdate}"], "subdate": header["{subdate}"],
            "doctype": header["{doctype}"], "type": header["{type}"],
            "tags": header["{tags}"], "status": header["{status}"],
            "docid": header["{docid}"],
        }
        header.update(assemble.doc_alias_tokens(
            meta, site=header["{sitename}"], generated=header["{generated_at}"]))
        header.update(rd_summary.get(doc.id, {
            "{rd_count}": "0", "{rd_titles}": "", "{rd_dates}": "",
        }))
        data = None
        if template_data is not None:
            try:
                data = render_docx(
                    Source("doc", header, rd_items.get(doc.id, []), body),
                    template_data, reserve_policy,
                )
            except DocxTemplateError:
                logger.warning("稿件 DOCX 模板不可用，回退无稿头导出", exc_info=True)
        if data is None:
            # 无模板时只保留标题与正文，不再强制附加旧 ASP 式稿头。
            data = html_to_docx(title, body, typography="standard")
        total_bytes += len(data)
        if total_bytes > max_bytes:
            return HttpResponse("导出内容过大，请减少选择篇数后重试", status=413,
                                content_type="text/plain; charset=utf-8")
        datas.append(data)

    if time.monotonic() - started > max_seconds:
        return HttpResponse("导出耗时过长，请减少选择篇数后重试", status=503,
                            content_type="text/plain; charset=utf-8")
    stamp = datetime.now().strftime("%Y%m%d%H%M")

    if merge:
        try:
            merged = merge_docx(datas)
        except Exception:  # noqa: BLE001 —— 损坏的稿件产物不应 500
            return HttpResponse("稿件文档合并失败", status=400,
                                content_type="text/plain; charset=utf-8")
        del datas
        name = f"稿件合并_{stamp}_{len(docs)}篇.{out_fmt}"
        if out_fmt == "pdf":
            try:
                pdf = office_pdf.convert_to_pdf(merged, ".docx")
            except office_pdf.PdfConversionError as exc:
                return HttpResponse(str(exc), status=503,
                                    content_type="text/plain; charset=utf-8")
            if (request.GET.get("raw") or "").strip() == "1":
                return inline_pdf_response(pdf, name)
            raw_url = request.get_full_path()
            raw_url += ("&" if "?" in raw_url else "?") + "raw=1"
            return pdf_stage_response(request, title=name, pdf_url=raw_url)
        if out_fmt == "odt":
            try:
                merged = office_pdf.convert_format(merged, ".docx", "odt")
            except office_pdf.PdfConversionError as exc:
                return HttpResponse(str(exc), status=503,
                                    content_type="text/plain; charset=utf-8")
            return attachment_response(merged, name, ODT_CONTENT_TYPE)
        return attachment_response(merged, name, DOCX_CONTENT_TYPE)

    if out_fmt == "odt":
        try:
            datas = office_pdf.convert_many(
                [(data, ".docx") for data in datas], "odt")
        except office_pdf.PdfConversionError as exc:
            return HttpResponse(str(exc), status=503,
                                content_type="text/plain; charset=utf-8")
        if sum(len(data) for data in datas) > max_bytes:
            return HttpResponse("导出内容过大，请减少选择篇数后重试", status=413,
                                content_type="text/plain; charset=utf-8")

    used_names: set[str] = set()

    def _zip_entries():
        for index, doc in enumerate(docs):
            data = datas[index]
            datas[index] = b""
            name = clean_filename(
                doc.title or "", out_fmt, prefix=doc.id, used=used_names
            )
            yield name, data

    return zip_response(_zip_entries(), f"稿件打包_{stamp}_{len(docs)}篇.zip")


def _doc_tokens(doc: Doc, users: dict[int, str], snapshot=None) -> dict[str, str]:
    """稿件模板的头部令牌；用户自行决定模板里保留哪些字段。"""
    from core import review as review_service

    platform = platform_service.platform_for_doc(doc.platform)
    main_name = users.get(doc.reporter_id, "")
    coops = list(collaborator_map([doc.id]).get(doc.id, {}).get("names", []))
    reporter = "、".join([name for name in [main_name, *coops] if name])
    type_name = ""
    columns: list[str] = []
    specials: list[str] = []
    for tag in tag_map([doc.id]).get(doc.id, []):
        kind = int(tag.get("kind") or 3)
        name = tag.get("name") or ""
        if kind == 2 and not type_name:
            type_name = name
        elif kind == 4 and name:
            columns.append(name)
        elif kind == 3 and name:
            specials.append(name)
    columns = columns or specials
    gjdate = _fmt_play_date(doc.play_at) or ""
    subdate = _fmt_datetime(doc.submitted_at) or ""
    status = review_service.basic_state(doc, snapshot)["status_text"]
    tags = "、".join([name for name in [type_name, *columns] if name])
    return {
        "{sitename}": site_name(),
        "{title}": doc.title or "",
        "{reporter}": reporter,
        "{gjdate}": gjdate,
        "{date}": gjdate,
        "{subdate}": subdate,
        "{doctype}": platform_service.doctype_label(platform),
        "{type}": platform["name"],
        "{tags}": tags,
        "{status}": status,
        "{docid}": f"#{doc.id}",
        "{generated_at}": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
