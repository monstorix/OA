"""稿件列表与批量操作：列表筛选、审稿、删除、批量挂接标签。

由原 docs_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import re

from datetime import datetime

from django.db import connection, transaction
from django.db.models import F, OuterRef, Subquery
from django.http import HttpResponseBadRequest
from django.urls import reverse
from django.shortcuts import redirect, render

from django.views.decorators.http import require_POST

from core.decorators import role_required
from core.doclist import collaborator_map as _collaborator_map
from core.doclist import doc_type_of as _doc_type
from core.doclist import fmt_datetime as _fmt_datetime
from core.doclist import short_datetime as _short_datetime
from core.doclist import fmt_play_date as _fmt_play_date
from core.doclist import status_of as _status
from core.doclist import tag_map as _tag_map

from core.models import Doc, DocEditLock, DocformTpl, DocReporter, DocRevision, DocTag, OAUser, Tag
from core.tagconfig import platform_cfg as _platform_cfg

from core import scope as doc_scope
from core.common import clamp_page, is_editor, page_slice, parse_ids, to_int, total_pages_of

ROWS_PER_PAGE = 30  # 稿件表行高更矮，每页比 PAGE_SIZE(20) 多放一些
SORT_KEYS = {"id", "play", "submit", "reporter"}
_REVDIFF_CLEAN = re.compile(r"[^\t\x1e\x1f\x20-\uffff]")
_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")

@role_required()
def doc_list(request):
    user = request.user
    sort_key = (request.GET.get("sort") or "").strip()
    sort_dir = (request.GET.get("dir") or "").strip()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"
    if sort_key not in SORT_KEYS:
        sort_key = ""

    # 可见范围统一由身份组权限决定（own/group/all）；原先按旧角色字段
    # `user.role == "jz"` 过滤，但该字段在权限重构后已无人赋值（恒为 guest），
    # 等于所有人都能看到全部稿件。
    queryset = Doc.objects.all().filter(doc_scope.filter_q(user))

    total = queryset.count()
    total_pages = total_pages_of(total, ROWS_PER_PAGE)
    page = clamp_page(request.GET.get("iPageNum"), total_pages)

    reporter_name = Subquery(
        OAUser.objects.filter(pk=OuterRef("Reporter")).values("username")[:1]
    )
    queryset = queryset.annotate(reporter_name=reporter_name)
    if sort_key == "play":
        order = F("gjdata").asc(nulls_last=True) if sort_dir == "asc" else F("gjdata").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "submit":
        order = F("DocData").asc(nulls_last=True) if sort_dir == "asc" else F("DocData").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "reporter":
        order = F("reporter_name").asc(nulls_last=True) if sort_dir == "asc" else F("reporter_name").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "id":
        queryset = queryset.order_by("id" if sort_dir == "asc" else "-id")
    else:
        queryset = queryset.order_by("-id")

    docs = page_slice(queryset, page, ROWS_PER_PAGE)
    doc_ids = [d.id for d in docs]
    tags = _tag_map(doc_ids)
    collaborators = _collaborator_map(doc_ids)
    platforms = _platform_cfg()

    rows = []
    for doc in docs:
        status = _status(doc.status)
        dtype = _doc_type(doc.type)
        platform_name, platform_color = platforms[dtype]
        rows.append(
            {
                "id": doc.id,
                "title": doc.DocTitle or "",
                "submit": _fmt_datetime(doc.DocData),
                "play": _fmt_play_date(doc.gjdata),
                "submit_short": _short_datetime(_fmt_datetime(doc.DocData)),
                "play_short": _short_datetime(_fmt_play_date(doc.gjdata)),
                "reporter": doc.reporter_name or "未知记者",
                "status": status,
                "type": dtype,
                "platform_name": platform_name,
                "platform_color": platform_color,
                "tags": tags.get(doc.id, []),
                "extra_count": collaborators.get(doc.id, {}).get("count", 0),
                "extra_names": "、".join(collaborators.get(doc.id, {}).get("names", [])),
                # 无编辑权时列表显示「阅读」而非「编辑」（避免点进去才被拒）
                "can_edit": doc_scope.can_edit(user, doc),
            }
        )

    current_sort = sort_key or "id"
    next_dir = "asc" if sort_dir == "desc" else "desc"

    denied_messages = {
        "edit": "无权限编辑该稿件：记者仅能编辑本人上稿或参与合作的稿件",
        "review": "无权限执行审稿操作：仅编辑与管理员可审稿",
        "del": "无权限删除稿件：仅编辑与管理员可删除",
        "area": "无权限访问该管理区域，已返回稿件库",
    }
    denied_msg = denied_messages.get((request.GET.get("denied") or "").strip(), "")
    if is_editor(user):
        newest_doc_id = Doc.objects.order_by("-id").values_list("id", flat=True).first() or 0
    else:
        newest_doc_id = 0

    return render(
        request,
        "docs/list.html",
        {
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "is_editor": is_editor(user),
            "scope_note": doc_scope.note(user),
            "newdoc_alert": is_editor(user),
            "newest_doc_id": newest_doc_id,
            "denied_msg": denied_msg,
            "sort_key": sort_key,
            "sort_dir": sort_dir,
            "current_sort": current_sort,
            "next_dir": next_dir,
            "page_base": f"?sort={sort_key}&dir={sort_dir}&iPageNum=" if sort_key else "?iPageNum=",
            "next_url": request.get_full_path(),
            "tag_options": list(Tag.objects.exclude(kind=1).order_by("kind", "id")),
            "docform_templates": list(DocformTpl.objects.order_by("id")),
            "batch_msg": (
                f"已为 {request.GET.get('tagged')} 篇稿件挂接标签。"
                if (request.GET.get("tagged") or "").isdigit()
                else ("标签无效，未执行挂接。" if request.GET.get("tagged") == "bad" else "")
            ),
        },
    )

@require_POST
@role_required()
def doc_batch_tag(request):
    if not is_editor(request.user):
        return redirect(reverse("docs_list") + "?denied=area")
    ids = parse_ids(request.POST)
    tag_id = to_int(request.POST.get("tagid"), 0)
    next_url = request.POST.get("next") or "/docs/"
    if not (next_url.startswith("/docs/") or next_url.startswith("/search/")):
        next_url = "/docs/"
    tag = Tag.objects.filter(pk=tag_id).first()
    if not ids or tag is None or to_int(tag.kind, 3) not in (2, 3):
        separator = "&" if "?" in next_url else "?"
        return redirect(f"{next_url}{separator}tagged=bad")
    kind = to_int(tag.kind, 3)
    existing = set(Doc.objects.filter(id__in=ids).values_list("id", flat=True))
    with transaction.atomic():
        with connection.cursor() as cur:
            for doc_id in ids:
                if doc_id not in existing:
                    continue
                if kind == 2:
                    cur.execute(
                        "DELETE FROM doc_tags WHERE doc_id=%s AND tags_id IN "
                        "(SELECT id FROM tags WHERE kind=2)",
                        [doc_id],
                    )
                cur.execute(
                    "INSERT INTO doc_tags (doc_id,tags_id) VALUES (%s,%s) "
                    "ON DUPLICATE KEY UPDATE tags_id=tags_id",
                    [doc_id, tag_id],
                )
    separator = "&" if "?" in next_url else "?"
    return redirect(f"{next_url}{separator}tagged={len(existing)}")

@require_POST
@role_required()
def doc_review(request, doc_id: int, st: int):
    if not is_editor(request.user):
        return redirect(reverse("docs_list") + "?denied=review")
    if st not in (1, 2):
        return HttpResponseBadRequest("审稿状态不合法")
    doc = Doc.objects.filter(pk=doc_id).first()
    if doc is None:
        return render(request, "docs/notfound.html", status=404)
    Doc.objects.filter(pk=doc_id).update(
        status=st, modder=request.user.id, modtime=datetime.now()
    )
    return redirect("docs_list")

@require_POST
@role_required()
def doc_delete(request, doc_id: int):
    if not is_editor(request.user):
        return redirect(reverse("docs_list") + "?denied=del")
    if not Doc.objects.filter(pk=doc_id).exists():
        return render(request, "docs/notfound.html", status=404)
    with transaction.atomic():
        DocTag.objects.filter(doc_id=doc_id).delete()
        DocReporter.objects.filter(doc_id=doc_id).delete()
        DocRevision.objects.filter(doc_id=doc_id).delete()
        DocEditLock.objects.filter(doc_id=doc_id).delete()
        Doc.objects.filter(pk=doc_id).delete()
    return redirect("docs_list")
