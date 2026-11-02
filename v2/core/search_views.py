"""稿件检索（v2）：对应旧站 search.asp 的无状态 GET 检索。

- 条件全部来自 URL（多标签页互不干扰、可刷新/收藏/分享）；
- 关键字对 DocTitlePlain / DocPlain 生成列做空白不敏感匹配；
- 记者可检索全站稿件，本人/合作稿件给「编辑」，其余给只读预览。
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from urllib.parse import urlencode

from django.db import connection
from django.db.models import Case, F, IntegerField, OuterRef, Q, Subquery, When
from django.shortcuts import render
from django.views.decorators.http import require_GET

from core.decorators import role_required
from core.doclist import collaborator_map, doc_type_of, fmt_datetime, fmt_play_date, status_of, tag_map
from core.models import Doc, DocTag, DocformTpl, OAUser, Tag
from core.tagconfig import platform_cfg

ROWS_PER_PAGE = 20
EDITOR_ROLES = {"bj", "admin"}
SPACE_RE = re.compile(r"[\t\n\v\f\r \u3000]+")
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def _is_editor(user) -> bool:
    return getattr(user, "role", "") in EDITOR_ROLES


def _strip_space(text: str | None) -> str:
    return SPACE_RE.sub("", text or "")


def _parse_date(raw: str | None) -> date | None:
    text = (raw or "").strip()
    match = DATE_RE.match(text)
    if not match:
        return None
    try:
        return date(*(int(x) for x in match.groups()))
    except ValueError:
        return None


def _to_int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _reporter_options() -> list[dict]:
    with connection.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT u.id, u.username FROM oauser u "
            "INNER JOIN doc d ON d.Reporter=u.id ORDER BY u.username"
        )
        return [{"id": row[0], "name": row[1] or ""} for row in cur.fetchall()]


@role_required()
def doc_search(request):
    user = request.user
    is_editor = _is_editor(user)
    submitted = (request.GET.get("ssxs") or "") == "shi"

    kw_raw = (request.GET.get("keyword") or "").strip()
    kw = _strip_space(kw_raw)
    scope = (request.GET.get("scope") or "").strip()
    if scope not in ("title", "content"):
        scope = ""
    jzmc = (request.GET.get("jzmc") or "").strip()
    type_raw = (request.GET.get("docType") or "").strip()
    tagid = _to_int(request.GET.get("tagid"), 0)
    gjdata = _parse_date(request.GET.get("gjdata"))
    ks = _parse_date(request.GET.get("docdataks"))
    js = _parse_date(request.GET.get("docdatajs"))
    legacy_day = _parse_date(request.GET.get("docdata"))
    if legacy_day and not (ks or js):
        ks = legacy_day
        js = legacy_day
    if ks and js and ks > js:
        ks, js = js, ks

    sort_key = (request.GET.get("sort") or "").strip()
    if sort_key not in ("id", "play", "submit", "reporter"):
        sort_key = ""
    sort_dir = (request.GET.get("dir") or "").strip()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"

    page = max(1, _to_int(request.GET.get("iPageNum"), 1))
    rows = []
    total = 0
    total_pages = 1
    page = 1
    if submitted:
        queryset = Doc.objects.all()
        if kw:
            if scope == "title":
                queryset = queryset.filter(DocTitlePlain__contains=kw)
            elif scope == "content":
                queryset = queryset.filter(DocPlain__contains=kw)
            else:
                queryset = queryset.filter(
                    Q(DocTitlePlain__contains=kw) | Q(DocPlain__contains=kw)
                )
        if jzmc:
            reporter_id = OAUser.objects.filter(username=jzmc).values_list("id", flat=True).first()
            if reporter_id is None:
                queryset = queryset.none()
            else:
                queryset = queryset.filter(Reporter=reporter_id)
        if type_raw in ("0", "1"):
            queryset = queryset.filter(type=int(type_raw))
        if tagid > 0:
            queryset = queryset.filter(
                id__in=DocTag.objects.filter(tags_id=tagid).values_list("doc_id", flat=True)
            )
        if gjdata:
            queryset = queryset.filter(gjdata__date=gjdata)
        if ks:
            queryset = queryset.filter(DocData__gte=datetime.combine(ks, time.min))
        if js:
            queryset = queryset.filter(
                DocData__lt=datetime.combine(js + timedelta(days=1), time.min)
            )

        total = queryset.count()
        total_pages = max(1, (total + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE)
        page = min(page, total_pages)

        reporter_name = Subquery(
            OAUser.objects.filter(pk=OuterRef("Reporter")).values("username")[:1]
        )
        queryset = queryset.annotate(reporter_name=reporter_name)
        title_hit = None
        if kw and scope != "content":
            title_hit = Case(
                When(DocTitlePlain__contains=kw, then=1),
                default=0,
                output_field=IntegerField(),
            )
            queryset = queryset.annotate(title_hit=title_hit)

        if sort_key == "play":
            order = F("gjdata").asc(nulls_last=True) if sort_dir == "asc" else F("gjdata").desc(nulls_last=True)
            queryset = queryset.order_by(order, "-id")
        elif sort_key == "submit":
            order = F("DocData").asc(nulls_last=True) if sort_dir == "asc" else F("DocData").desc(nulls_last=True)
            queryset = queryset.order_by(order, "-id")
        elif sort_key == "reporter":
            order = (
                F("reporter_name").asc(nulls_last=True)
                if sort_dir == "asc"
                else F("reporter_name").desc(nulls_last=True)
            )
            queryset = queryset.order_by(order, "-id")
        elif sort_key == "id":
            queryset = queryset.order_by("id" if sort_dir == "asc" else "-id")
        elif title_hit is not None:
            queryset = queryset.order_by("-title_hit", "-id")
        else:
            queryset = queryset.order_by("-id")

        offset = (page - 1) * ROWS_PER_PAGE
        docs = list(queryset[offset : offset + ROWS_PER_PAGE])
        doc_ids = [doc.id for doc in docs]
        tags = tag_map(doc_ids)
        collaborators = collaborator_map(doc_ids)
        platforms = platform_cfg()

        own_ids: set[int] = set()
        if not is_editor and doc_ids:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT doc_id FROM doc_reporters WHERE user_id=%s AND doc_id IN ("
                    + ",".join(["%s"] * len(doc_ids))
                    + ")",
                    [user.id, *doc_ids],
                )
                own_ids = {int(row[0]) for row in cur.fetchall()}

        for doc in docs:
            status = status_of(doc.status)
            dtype = doc_type_of(doc.type)
            platform_name, platform_color = platforms[dtype]
            own = is_editor or doc.Reporter == user.id or doc.id in own_ids
            rows.append(
                {
                    "id": doc.id,
                    "title": doc.DocTitle or "",
                    "submit": fmt_datetime(doc.DocData),
                    "play": fmt_play_date(doc.gjdata),
                    "reporter": doc.reporter_name or "未知记者",
                    "status": status,
                    "type": dtype,
                    "platform_name": platform_name,
                    "platform_color": platform_color,
                    "tags": tags.get(doc.id, []),
                    "extra_count": collaborators.get(doc.id, {}).get("count", 0),
                    "extra_names": "、".join(collaborators.get(doc.id, {}).get("names", [])),
                    "own": own,
                }
            )

    params = {
        "ssxs": "shi",
        "keyword": kw_raw,
        "scope": scope,
        "jzmc": jzmc,
        "docType": type_raw,
        "tagid": str(tagid) if tagid else "",
        "gjdata": gjdata.strftime("%Y-%m-%d") if gjdata else "",
        "docdataks": ks.strftime("%Y-%m-%d") if ks else "",
        "docdatajs": js.strftime("%Y-%m-%d") if js else "",
        "sort": sort_key,
        "dir": sort_dir,
    }
    page_base = "?" + urlencode({k: v for k, v in params.items() if v}) + "&iPageNum="

    current_sort = sort_key or ("title" if kw and scope != "content" else "id")
    next_dir = "asc" if sort_dir == "desc" else "desc"

    def build_sort_link(key: str, direction: str) -> str:
        values = {k: v for k, v in params.items() if v and k not in ("sort", "dir", "ssxs")}
        if not (key == "id" and direction == "desc"):
            values["sort"] = key
            values["dir"] = direction
        return "/search/?" + urlencode({"ssxs": "shi", **values})

    sort_links = {
        key: build_sort_link(key, next_dir if current_sort == key else "desc")
        for key in ("id", "play", "submit", "reporter")
    }
    return render(
        request,
        "search/index.html",
        {
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "submitted": submitted,
            "kw": kw_raw,
            "scope": scope,
            "jzmc": jzmc,
            "type_filter": type_raw,
            "tagid": tagid,
            "gjdata": gjdata.strftime("%Y-%m-%d") if gjdata else "",
            "docdataks": ks.strftime("%Y-%m-%d") if ks else "",
            "docdatajs": js.strftime("%Y-%m-%d") if js else "",
            "sort_key": sort_key,
            "sort_dir": sort_dir,
            "current_sort": current_sort,
            "next_dir": next_dir,
            "sort_links": sort_links,
            "page_base": page_base,
            "is_editor": is_editor,
            "reporter_options": _reporter_options(),
            "tag_options": list(Tag.objects.exclude(kind=1).order_by("kind", "id")),
            "docform_templates": list(DocformTpl.objects.order_by("id")),
            "next_url": request.get_full_path(),
            "batch_msg": (
                f"已为 {request.GET.get('tagged')} 篇稿件挂接标签。"
                if (request.GET.get("tagged") or "").isdigit()
                else ("标签无效，未执行挂接。" if request.GET.get("tagged") == "bad" else "")
            ),
        },
    )


@require_GET
@role_required()
def doc_preview(request, doc_id: int):
    doc = Doc.objects.filter(pk=doc_id).first()
    if doc is None:
        return render(request, "docs/notfound.html", status=404)
    platforms = platform_cfg()
    dtype = doc_type_of(doc.type)
    status = status_of(doc.status)
    reporter = OAUser.objects.filter(pk=doc.Reporter).values_list("username", flat=True).first() or "未知记者"
    tags = tag_map([doc.id]).get(doc.id, [])
    content = doc.DocContent or ""
    response = render(
        request,
        "search/preview.html",
        {
            "doc": doc,
            "title": doc.DocTitle or "",
            "reporter": reporter,
            "play_date": fmt_play_date(doc.gjdata),
            "submit_time": fmt_datetime(doc.DocData),
            "platform_name": platforms[dtype][0],
            "platform_color": platforms[dtype][1],
            "tags": tags,
            "status": status,
            "status_text": {1: "已通过", 2: "未通过"}.get(status, "未审"),
            "content": content,
        },
    )
    response["Content-Security-Policy"] = (
        "sandbox; default-src 'none'; style-src 'unsafe-inline'; "
        "img-src * data:; font-src * data:"
    )
    return response
