"""稿件导出：单篇 docx、批量打包 zip。

由原 docs_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import re

from datetime import datetime

from django.db.models import Q
from django.http import HttpResponseBadRequest

from django.views.decorators.http import require_POST

from core.decorators import role_required

from core.doclist import doc_type_of as _doc_type
from core.doclist import fmt_datetime as _fmt_datetime
from core.doclist import fmt_play_date as _fmt_play_date
from core.doclist import status_of as _status

from core.docx_export import html_to_docx
from core.http_utils import clean_filename, docx_response, zip_response
from core.models import Doc, DocReporter, OAUser
from core.tagconfig import platform_cfg as _platform_cfg

from core.common import parse_ids, is_editor

ROWS_PER_PAGE = 30
SORT_KEYS = {"id", "play", "submit", "reporter"}
EDITOR_UROLES = {"编辑", "管理员", "总监", "副总", "制片人", "责任编辑"}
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
    used_names: set[str] = set()
    entries: list[tuple[str, bytes]] = []
    if True:
        for doc in docs:
            dtype = _doc_type(doc.type)
            header = [
                "类型：" + platforms[dtype][0] + "　　记者：" + users.get(doc.Reporter, "未知记者"),
                "播出日期：" + (_fmt_play_date(doc.gjdata) or "—")
                + "　　提交：" + (_fmt_datetime(doc.DocData) or "—")
                + "　　审核：" + {1: "已通过", 2: "未通过"}.get(_status(doc.status), "未审"),
            ]
            data = html_to_docx(doc.DocTitle or "未命名稿件", doc.DocContent or "", header_lines=header)
            name = clean_filename(doc.DocTitle or "", "docx", prefix=doc.id, used=used_names)
            entries.append((name, data))

    return zip_response(entries, f"稿件打包_{datetime.now().strftime('%Y%m%d%H%M')}_{len(docs)}篇.zip")
