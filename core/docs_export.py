"""稿件导出：单篇 docx、批量打包 zip。

由原 docs_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import logging
import re

from datetime import datetime

from django.db.models import Q
from django.http import HttpResponseBadRequest

from django.views.decorators.http import require_POST

from core.decorators import role_required

from core.doclist import collaborator_map, tag_map
from core.doclist import doc_type_of as _doc_type
from core.doclist import fmt_datetime as _fmt_datetime
from core.doclist import fmt_play_date as _fmt_play_date
from core.doclist import status_of as _status

from core.docx_export import html_to_docx
from core import htmlsan
from core.http_utils import clean_filename, docx_response, zip_response
from core.models import Doc, DocReporter, OAUser
from core.output import assemble
from core.output.docx import DocxTemplateError
from core.output.pipeline import render_docx
from core.output.sources import Source
from core.formtypes import source_kinds
from core.output.templates import resolve_template_info_for
from core.siteconfig import site_name
from core.tagconfig import platform_cfg as _platform_cfg

from core.common import parse_ids, is_editor

logger = logging.getLogger("oa.templates")

_REVDIFF_CLEAN = re.compile(r"[^\t\x1e\x1f\x20-\uffff]")
_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")

@require_POST
@role_required()
def doc_export_docx(request):
    """单篇稿件导出为原生 .docx。

    以**提交的标题与正文**为准，因此未保存的草稿也能导出（与旧站行为一致）。
    """
    title = (request.POST.get("DocTitle") or "").strip() or "未命名稿件"
    content = request.POST.get("EditorContent") or ""
    return docx_response(html_to_docx(title, content), clean_filename(title, "docx"))

@role_required()
def doc_batch_download(request):
    ids = parse_ids(request.GET)
    if not ids:
        return HttpResponseBadRequest("未选择稿件")
    if len(ids) > 100:
        return HttpResponseBadRequest("一次最多打包 100 篇稿件")
    user = request.user
    queryset = Doc.objects.filter(id__in=ids)
    if not is_editor(user):
        bound_ids = set(
            DocReporter.objects.filter(doc_id__in=ids, user_id=user.id)
            .values_list("doc_id", flat=True)
        )
        queryset = queryset.filter(Q(Reporter=user.id) | Q(id__in=bound_ids))
    found = {doc.id: doc for doc in queryset}
    docs = [found[doc_id] for doc_id in ids if doc_id in found]
    if not docs:
        return HttpResponseBadRequest("没有可下载的稿件")

    platforms = _platform_cfg()
    users = dict(
        OAUser.objects.filter(id__in=[d.Reporter for d in docs if d.Reporter]).values_list("id", "username")
    )
    template_path, reserve_policy = resolve_template_info_for(source_kinds("doc"), "docx")
    template_data = None
    if template_path is not None and template_path.exists():
        try:
            template_data = template_path.read_bytes()
        except OSError:
            logger.warning("稿件 DOCX 模板读取失败，回退无稿头导出", exc_info=True)

    rd_items, rd_summary = assemble.related_rundown_map([doc.id for doc in docs])
    used_names: set[str] = set()
    entries: list[tuple[str, bytes]] = []
    for doc in docs:
        body = htmlsan.clean(doc.DocContent or "")
        title = doc.DocTitle or "未命名稿件"
        header = _doc_tokens(doc, platforms, users)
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
            data = html_to_docx(title, body)
        name = clean_filename(doc.DocTitle or "", "docx", prefix=doc.id, used=used_names)
        entries.append((name, data))

    return zip_response(entries, f"稿件打包_{datetime.now().strftime('%Y%m%d%H%M')}_{len(docs)}篇.zip")


def _doc_tokens(doc: Doc, platforms, users: dict[int, str]) -> dict[str, str]:
    """稿件模板的头部令牌；用户自行决定模板里保留哪些字段。"""
    dtype = _doc_type(doc.type)
    main_name = users.get(doc.Reporter, "")
    coops = list(collaborator_map([doc.id]).get(doc.id, {}).get("names", []))
    reporter = "、".join([name for name in [main_name, *coops] if name])
    type_name = ""
    columns: list[str] = []
    for tag in tag_map([doc.id]).get(doc.id, []):
        kind = int(tag.get("kind") or 3)
        name = tag.get("name") or ""
        if kind == 2 and not type_name:
            type_name = name
        elif kind != 1 and name:
            columns.append(name)
    gjdate = _fmt_play_date(doc.gjdata) or ""
    subdate = _fmt_datetime(doc.DocData) or ""
    status = {1: "已通过", 2: "未通过"}.get(_status(doc.status), "未审")
    tags = "、".join([name for name in [type_name, *columns] if name])
    return {
        "{sitename}": site_name(),
        "{title}": doc.DocTitle or "",
        "{reporter}": reporter,
        "{gjdate}": gjdate,
        "{date}": gjdate,
        "{subdate}": subdate,
        "{doctype}": "新媒体稿件" if dtype == 1 else "标准稿件",
        "{type}": platforms[dtype][0],
        "{tags}": tags,
        "{status}": status,
        "{docid}": f"#{doc.id}",
        "{generated_at}": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
