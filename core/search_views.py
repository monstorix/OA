"""稿件检索（v2）：对应旧站 search.asp 的无状态 GET 检索。

- 条件全部来自 URL（多标签页互不干扰、可刷新/收藏/分享）；
- 关键字对 DocTitlePlain / DocPlain 生成列做空白不敏感匹配；
- 记者可检索全站稿件，本人/合作稿件给「编辑」，其余给只读预览。
"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db.models import F, OuterRef, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils.html import escape
from django.views.decorators.http import require_GET

from core.decorators import require_perm
from core.doclist import collaborator_map, fmt_datetime, fmt_play_date, short_datetime, tag_map
from core import doclist as doclist_mod
from core.models import Doc, DocReporter, DocTag, OAUser, Tag
from core import office_pdf, platforms as platform_service, rbac, search_index
from core import review as review_service
from core import scope as doc_scope
from core import htmlsan
from core.common import PAGE_SIZE, paginate, parse_date, to_int

SPACE_RE = re.compile(r"[\t\n\v\f\r \u3000]+")

def _strip_space(text: str | None) -> str:
    return SPACE_RE.sub("", text or "")

def _highlight(text: str, kw: str) -> str:
    """把命中关键字包成 <mark>，其余部分转义。

    与检索口径一致：对「去掉空白后包含」的命中做展示时，
    允许关键字各字符之间夹任意空白（如搜「央视新闻」也能高亮「央视 新闻」）。
    """
    if not kw or len(kw) > 30:
        return escape(text)
    pattern = re.compile(r"\s*".join(re.escape(ch) for ch in kw), re.IGNORECASE)
    # 先把命中区间合并（关键字只有一个字符时，相邻字会各成一个区间，
    # 相邻两个 <mark> 各带内距，看上去像凭空多了空格）
    ranges: list[list[int]] = []
    for match in pattern.finditer(text):
        if match.start() == match.end():
            continue
        if ranges and match.start() <= ranges[-1][1]:
            ranges[-1][1] = match.end()
        else:
            ranges.append([match.start(), match.end()])
    parts: list[str] = []
    last = 0
    for start, end in ranges:
        parts.append(escape(text[last:start]))
        parts.append("<mark>%s</mark>" % escape(text[start:end]))
        last = end
    parts.append(escape(text[last:]))
    return "".join(parts)

def _reporter_options() -> list[dict]:
    users = OAUser.objects.filter(
        id__in=Doc.objects.exclude(reporter_id__isnull=True).values("reporter_id")
    ).order_by("username")
    return [{"id": user.id, "name": user.username or ""} for user in users]

@login_required
def doc_search(request):
    denied = require_perm(request, "search.use", raise_exception=True)
    if denied:
        return denied
    user = request.user
    is_editor = rbac.has_perm(user, "docs.edit.any")
    # 参数规范化：新名优先、旧 ASP 名兼容（已有书签/外链不失效）。
    # 旧名：ssxs(提交标志) / jzmc(记者) / docType / tagid / gjdata / docdataks / docdatajs / iPageNum
    def _get(*names, default=""):
        for name in names:
            value = request.GET.get(name)
            if value not in (None, ""):
                return value
        return default

    submitted = (request.GET.get("q") == "1" or _get("ssxs") == "shi"
                 or bool(_get("keyword")))

    kw_raw = _get("keyword").strip()
    kw = _strip_space(kw_raw)
    scope = (request.GET.get("scope") or "").strip()
    if scope not in ("title", "content"):
        scope = ""
    jzmc = _get("reporter", "jzmc").strip()
    type_raw = _get("platform", "type", "docType").strip()
    selected_platform = (
        platform_service.resolve_platform(type_raw) if type_raw else None
    )
    type_code = selected_platform["code"] if selected_platform else ""
    tagid = to_int(_get("tag", "tagid"), 0)
    gjdata = parse_date(_get("play", "gjdata", "gjdate"))
    ks = parse_date(_get("from", "docdataks"))
    js = parse_date(_get("to", "docdatajs"))
    legacy_day = parse_date(_get("docdata"))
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

    page = max(1, to_int(_get("page", "iPageNum"), 1))
    rows = []
    total = 0
    total_pages = 1
    if submitted:
        # 可见范围由身份组权限决定（own / group / all），与预览口径一致；
        # 回收站（deleted_at）与冷备池（pool=1）默认不进检索——与稿件库同口径，
        # 否则「移入冷备池」后列表消失了、检索里还能搜到，看起来就像没生效。
        queryset = Doc.objects.select_related("platform").filter(doc_scope.filter_q(user)).filter(
            doclist_mod.pool_q(doclist_mod.archive_include_enabled())
        )
        if kw:
            # 匹配口径由 search_index 统一：PG 上显式 C collation（列 collation 是
            # 非确定性的 oa_ci，裸 LIKE 在 2 万行要 30s 以上）。
            annotations = search_index.kw_annotations(scope)
            if annotations:
                queryset = queryset.annotate(**annotations)
            queryset = queryset.filter(search_index.kw_predicate(kw, scope))
        if jzmc:
            reporter_id = OAUser.objects.filter(username=jzmc).values_list("id", flat=True).first()
            if reporter_id is None:
                queryset = queryset.none()
            else:
                queryset = queryset.filter(reporter_id=reporter_id)
        if selected_platform:
            queryset = queryset.filter(platform_service.doc_filter(selected_platform))
        if tagid > 0:
            queryset = queryset.filter(
                id__in=DocTag.objects.filter(tag_id=tagid).values_list("doc_id", flat=True)
            )
        if gjdata:
            queryset = queryset.filter(play_at__date=gjdata)
        if ks:
            queryset = queryset.filter(submitted_at__gte=datetime.combine(ks, time.min))
        if js:
            queryset = queryset.filter(
                submitted_at__lt=datetime.combine(js + timedelta(days=1), time.min)
            )

        reporter_name = Subquery(
            OAUser.objects.filter(pk=OuterRef("reporter_id")).values("username")[:1]
        )
        queryset = queryset.annotate(reporter_name=reporter_name)
        title_hit = None
        if kw and scope != "content":
            title_hit = search_index.title_hit_case(kw)
            queryset = queryset.annotate(title_hit=title_hit)

        if sort_key == "play":
            order = F("play_at").asc(nulls_last=True) if sort_dir == "asc" else F("play_at").desc(nulls_last=True)
            queryset = queryset.order_by(order, "-id")
        elif sort_key == "submit":
            order = F("submitted_at").asc(nulls_last=True) if sort_dir == "asc" else F("submitted_at").desc(nulls_last=True)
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

        docs, page, total_pages, total = paginate(queryset, _get("page", "iPageNum"), PAGE_SIZE)
        doc_ids = [doc.id for doc in docs]
        tags = tag_map(doc_ids)
        collaborators = collaborator_map(doc_ids)

        own_ids: set[int] = set()
        if not is_editor and doc_ids:
            own_ids = set(
                DocReporter.objects.filter(
                    doc_id__in=doc_ids, user_id=user.id
                ).values_list("doc_id", flat=True)
            )

        review_snapshot = review_service.load_snapshot()
        for doc in docs:
            state = review_service.basic_state(doc, review_snapshot)
            status = state["status"]
            dtype = doc.platform_id or platform_service.default_code()
            platform = platform_service.platform_for_doc(doc.platform)
            own = is_editor or doc.reporter_id == user.id or doc.id in own_ids
            rows.append(
                {
                    "id": doc.id,
                    "title": doc.title or "",
                    "title_html": _highlight(doc.title or "", kw),
                    "submit": fmt_datetime(doc.submitted_at),
                    "play": fmt_play_date(doc.play_at),
                    "submit_short": short_datetime(fmt_datetime(doc.submitted_at)),
                    "play_short": short_datetime(fmt_play_date(doc.play_at)),
                    "reporter": doc.reporter_name or "未知记者",
                    "status": status,
                    "status_text": state["status_text"],
                    "status_tip": state["status_tip"],
                    "review_stale": state["stale"],
                    "review_approved_ver": state["approved_ver"],
                    "review_ver": state["ver"],
                    "type": dtype,
                    "platform_code": platform["code"],
                    "platform_name": platform["name"],
                    "platform_color": platform["color"],
                    "platform_icon": platform["icon"],
                    "tags": tags.get(doc.id, []),
                    "extra_count": collaborators.get(doc.id, {}).get("count", 0),
                    "extra_names": "、".join(collaborators.get(doc.id, {}).get("names", [])),
                    "own": own,
                }
            )

    # 生成链接时一律用新参数名（旧名只在入口兼容），URL 不再出现 abbr. ASP 命名
    params = {
        "q": "1",
        "keyword": kw_raw,
        "scope": scope,
        "reporter": jzmc,
        "platform": type_code,
        "tag": str(tagid) if tagid else "",
        "play": gjdata.strftime("%Y-%m-%d") if gjdata else "",
        "from": ks.strftime("%Y-%m-%d") if ks else "",
        "to": js.strftime("%Y-%m-%d") if js else "",
        "sort": sort_key,
        "dir": sort_dir,
    }
    page_base = "?" + urlencode({k: v for k, v in params.items() if v}) + "&page="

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
    # 检索页顶部摘要：已生效条件 + 高级筛选项计数（决定折叠区是否默认展开）
    active_filters = []
    if kw_raw:
        active_filters.append("关键字：%s" % kw_raw[:40])
    if jzmc:
        active_filters.append("记者：%s" % jzmc)
    if selected_platform:
        active_filters.append("平台：%s" % selected_platform["name"])
    if tagid:
        tag_row = Tag.objects.filter(pk=tagid).first()
        active_filters.append("标签：%s" % (tag_row.name if tag_row else tagid))
    if gjdata:
        active_filters.append("播出日期：%s" % gjdata.strftime("%Y-%m-%d"))
    if ks or js:
        active_filters.append("提交时间：%s ~ %s" % (
            ks.strftime("%Y-%m-%d") if ks else "…",
            js.strftime("%Y-%m-%d") if js else "…"))
    adv_count = sum(1 for value in (jzmc, type_code, tagid, gjdata, ks, js) if value)

    batch_msg = ""
    if (request.GET.get("classified") or "") == "1":
        batch_msg = (
            "已按规则处理 %s 篇：更新平台 %s 篇、类型标签 %s 篇、追加专栏 %s 条。"
            % (
                to_int(request.GET.get("scanned"), 0),
                to_int(request.GET.get("platform"), 0),
                to_int(request.GET.get("type"), 0),
                to_int(request.GET.get("columns"), 0),
            )
        )
    elif (request.GET.get("tagged") or "").isdigit():
        if request.GET.get("platform_changed") == "1":
            batch_msg = f"已为 {request.GET.get('tagged')} 篇稿件更新平台并处理标签。"
        else:
            batch_msg = f"已为 {request.GET.get('tagged')} 篇稿件挂接标签。"
    elif request.GET.get("tagged") == "bad":
        batch_msg = "标签无效，未执行挂接。"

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
            "type_filter": type_code,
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
            "search_scope": doc_scope.scope_of(user),
            "scope_note": doc_scope.note(user),
            "scope_label": doc_scope.short_note(user),
            "reporter_options": _reporter_options(),
            "tag_options": list(Tag.objects.exclude(kind=1).order_by("kind", "id")),
            "platform_options": platform_service.choices(current_code=type_code),
            "next_url": request.get_full_path(),
            "odf_available": office_pdf.available(),
            "active_filters": active_filters,
            "adv_active": bool(adv_count),
            "adv_count": adv_count,
            "batch_msg": batch_msg,
        },
    )

@require_GET
@login_required
def doc_preview(request, doc_id: int):
    # 回收站里的稿子直接当不存在（避免软删后还能通过直链读到正文）
    doc = get_object_or_404(
        Doc.objects.select_related("platform"), pk=doc_id, deleted_at__isnull=True)
    # 预览走与检索相同的可见范围：越权访问一律按「不存在」处理，避免探测
    if not rbac.has_perm(request.user, "search.use") or not doc_scope.can_see(request.user, doc):
        raise Http404
    platform = platform_service.platform_for_doc(doc.platform)
    review_state = review_service.basic_state(doc)
    status = review_state["status"]
    reporter = OAUser.objects.filter(pk=doc.reporter_id).values_list("username", flat=True).first() or "未知记者"
    tags = tag_map([doc.id]).get(doc.id, [])
    content = htmlsan.clean(doc.content or "")
    response = render(
        request,
        "search/preview.html",
        {
            "doc": doc,
            "title": doc.title or "",
            "reporter": reporter,
            "play_date": fmt_play_date(doc.play_at),
            "submit_time": fmt_datetime(doc.submitted_at),
            "platform_name": platform["name"],
            "platform_color": platform["color"],
            "platform_icon": platform["icon"],
            "tags": tags,
            "status": status,
            "status_text": review_state["status_text"],
            "status_tip": review_state["status_tip"],
            "review_stale": review_state["stale"],
            "review_stale_tip": review_state["stale_tip"],
            "review_approved_ver": review_state["approved_ver"],
            "review_ver": review_state["ver"],
            "content": content,
        },
    )
    # 正文敏感：禁止任何缓存（v1/docexport.asp 经验——防陈旧正文与越权缓存）
    response["Cache-Control"] = "no-store"
    response["Content-Security-Policy"] = (
        "sandbox; default-src 'none'; style-src 'unsafe-inline'; "
        "img-src * data:; font-src * data:"
    )
    return response
