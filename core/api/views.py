"""API v1 只读端点：稿件列表/详情/正文、串联单、审播单。

口径按契约 v0 与 2026-11-06 拍板：
- 同期声：段首 `【同期声】` 及常见变体，`kind=sync`；
- 可见范围：服务令牌按静态 `data_scope` 过滤（旧 token 为空兼容全站）；PAT/OAuth 按用户身份组可见范围实时推导；
- 删除同步：`include_deleted=1` 需要 `docs.deleted.read`，并返回 `deleted_at`。
"""

from __future__ import annotations

import hashlib
import json

from datetime import datetime, time, timedelta

from django.db.models import Q
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.urls import reverse

from core import columns as column_service
from core import doclist, htmlsan, platforms as platform_service, rd_common, search_index, wechat_themes
from core.api import (
    SCOPE_DOCS_READ,
    SCOPE_DOCS_TEXT,
    SCOPE_RUNDOWNS_READ,
)
from core.api.auth import api_endpoint
from core.api.http import (
    ApiForbidden,
    ApiParamError,
    date_param,
    datetime_param,
    envelope,
    fmt_date,
    fmt_datetime,
    int_param,
    opt_int_param,
)
from core.api.text import html_to_plain, paragraphs
from core.output import wechat as wechat_output
from core.semantic_rules import strip_leading_title_html, strip_leading_title_plain
from core.models import Doc, DocTag, OAUser, Rundown, RundownCol, Tag

PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 100


def _include_deleted(request) -> bool:
    value = (request.GET.get("include_deleted") or "").strip() == "1"
    if value and not request.api_scope.include_deleted_allowed():
        raise ApiForbidden("token 缺少所需 scope：docs.deleted.read")
    return value


def _doc_queryset(include_deleted: bool, api_scope):
    qs = api_scope.filter_docs(Doc.objects.select_related("platform"))
    if not include_deleted:
        qs = qs.filter(deleted_at__isnull=True)
    return qs


def _doc_or_404(doc_id: int, include_deleted: bool, api_scope) -> Doc:
    return get_object_or_404(_doc_queryset(include_deleted, api_scope), pk=doc_id)


def _etag(doc: Doc) -> str:
    stamp = "%s|%s|%s" % (doc.id, doc.ver or 1, fmt_datetime(doc.modtime or doc.submitted_at))
    return hashlib.sha1(stamp.encode("utf-8")).hexdigest()[:16]


def _tag_items(doc_ids: list[int]) -> dict[int, list[dict]]:
    """只保留契约字段（id/name/kind），不暴露主题色等站内展示字段。"""
    return {
        doc_id: [
            {"id": tag["id"], "name": tag["name"], "kind": tag["kind"]}
            for tag in tags
        ]
        for doc_id, tags in doclist.tag_map(doc_ids).items()
    }


def _reporter_names(docs) -> dict[int, str]:
    ids = {int(doc.reporter_id) for doc in docs if doc.reporter_id}
    return dict(OAUser.objects.filter(id__in=ids).values_list("id", "username"))


def _platform_brief(doc: Doc) -> dict:
    platform = platform_service.platform_for_doc(doc.platform)
    return {
        "code": platform["code"],
        "name": platform["name"],
        "doctype_label": platform_service.doctype_label(platform),
    }


def _review_brief(doc: Doc, snapshot=None) -> dict:
    from core import review as review_service

    state = review_service.basic_state(doc, snapshot)
    return {
        "stage": state["stage_name"],
        "stage_order": state["stage_order"],
        "round": state["round"],
        "outdated": state["stale"],
        "approved_ver": state["approved_ver"],
    }


def _doc_item(doc: Doc, tags: dict[int, list[dict]], names: dict[int, str],
              snapshot=None) -> dict:
    review = _review_brief(doc, snapshot)
    return {
        "id": doc.id,
        "title": doc.title or "",
        "gjdata": fmt_date(doc.play_at),
        "status": int(doc.status or 0),
        "review_stage": review["stage"],
        "review_stage_order": review["stage_order"],
        "review_round": review["round"],
        "review_outdated": review["outdated"],
        "platform": _platform_brief(doc),
        "reporter": {
            "id": int(doc.reporter_id or 0),
            "name": names.get(int(doc.reporter_id or 0), ""),
        },
        "tags": tags.get(doc.id, []),
        "ver": int(doc.ver or 1),
        "updated_at": fmt_datetime(doc.modtime or doc.submitted_at),
        "deleted_at": fmt_datetime(doc.deleted_at) or None,
        "content_url": reverse("api_v1:doc_content", args=[doc.id]),
        # 字幕客户端通常直接要段落数组；给出完整 URL，避免客户端拼查询串。
        "paragraphs_url": reverse("api_v1:doc_content", args=[doc.id])
        + "?format=paragraphs",
    }


def _apply_filters(qs, request):
    keyword = (request.GET.get("q") or "").strip()[:100]
    if keyword:
        qs = qs.annotate(**search_index.kw_annotations("title")).filter(
            search_index.kw_predicate(keyword, "title"))

    status = opt_int_param(request, "status")
    if status is not None:
        if status not in (0, 1, 2):
            raise ApiParamError("status 只能是 0/1/2")
        qs = qs.filter(status=status)

    platform_raw = (request.GET.get("platform") or "").strip()
    if platform_raw:
        selected = platform_service.resolve_platform(platform_raw)
        if selected is None:
            raise ApiParamError("platform 平台不存在")
        qs = qs.filter(platform_service.doc_filter(selected))

    reporter = opt_int_param(request, "reporter")
    if reporter is not None:
        if reporter <= 0:
            raise ApiParamError("reporter 必须是正整数")
        qs = qs.filter(reporter_id=reporter)

    tag = opt_int_param(request, "tag")
    if tag is not None:
        if tag <= 0:
            raise ApiParamError("tag 必须是正整数")
        qs = qs.filter(id__in=DocTag.objects.filter(tag_id=tag).values("doc_id"))

    date_from = date_param(request, "gjdata_from")
    date_to = date_param(request, "gjdata_to")
    if date_from:
        qs = qs.filter(play_at__gte=datetime.combine(date_from, time.min))
    if date_to:
        # 闭区间含当天：用「小于次日 0 点」，仍可走 gjdata 索引
        qs = qs.filter(play_at__lt=datetime.combine(date_to + timedelta(days=1), time.min))
    return qs


@api_endpoint(SCOPE_DOCS_READ)
def docs_list(request):
    page = int_param(request, "page", 1, minimum=1)
    page_size = int_param(
        request, "page_size", PAGE_SIZE_DEFAULT, minimum=1, maximum=PAGE_SIZE_MAX
    )
    include_deleted = _include_deleted(request)
    updated_since = datetime_param(request, "updated_since")
    sort = (request.GET.get("sort") or "id").strip()
    if sort != "id":
        raise ApiParamError("sort 仅支持 id")
    direction = (request.GET.get("dir") or "asc").strip().lower()
    if direction not in ("asc", "desc"):
        raise ApiParamError("dir 只能是 asc 或 desc")

    qs = _doc_queryset(include_deleted, request.api_scope).defer("content", "plain")
    qs = _apply_filters(qs, request)
    if updated_since:
        # 历史稿件的 modtime 可能为空；用 DocData 兜底，否则旧稿永远进不了增量
        qs = qs.annotate(updated_at=Coalesce("modtime", "submitted_at"))
        qs = qs.filter(updated_at__gte=updated_since)
        qs = qs.order_by("updated_at", "id")
    else:
        qs = qs.order_by("id" if direction == "asc" else "-id")

    total = qs.count()
    offset = (page - 1) * page_size
    docs = list(qs[offset:offset + page_size])
    tags = _tag_items([doc.id for doc in docs])
    names = _reporter_names(docs)
    from core import review as review_service

    snapshot = review_service.load_snapshot()
    items = [_doc_item(doc, tags, names, snapshot) for doc in docs]

    return envelope(
        {"items": items},
        meta={
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": (total + page_size - 1) // page_size,
        },
    )


@api_endpoint(SCOPE_DOCS_READ)
def doc_detail(request, doc_id: int):
    include_deleted = _include_deleted(request)
    doc = _doc_or_404(doc_id, include_deleted, request.api_scope)
    tags = _tag_items([doc.id])
    names = _reporter_names([doc])
    item = _doc_item(doc, tags, names)
    item["etag"] = _etag(doc)
    return envelope(item)


@api_endpoint(SCOPE_DOCS_TEXT)
def doc_content(request, doc_id: int):
    fmt = (request.GET.get("format") or "html").strip().lower()
    if fmt not in ("html", "plain", "paragraphs"):
        raise ApiParamError("format 只能是 html/plain/paragraphs")
    include_deleted = _include_deleted(request)
    mark_sync = (request.GET.get("sync") or "1") != "0"
    doc = _doc_or_404(doc_id, include_deleted, request.api_scope)

    review = _review_brief(doc)
    data = {
        "id": doc.id,
        "title": doc.title or "",
        "gjdata": fmt_date(doc.play_at),
        "status": int(doc.status or 0),
        "review_stage": review["stage"],
        "review_stage_order": review["stage_order"],
        "review_round": review["round"],
        "review_outdated": review["outdated"],
        "platform": _platform_brief(doc),
        "ver": int(doc.ver or 1),
        "updated_at": fmt_datetime(doc.modtime or doc.submitted_at),
        "etag": _etag(doc),
        "format": fmt,
    }
    title = doc.title or ""
    if fmt == "html":
        # 稿件正文常把标题作为第一个 <p> 粘贴进来；API 不应把标题当正文返回。
        data["content"] = strip_leading_title_html(
            htmlsan.clean(doc.content or ""), title)
    elif fmt == "plain":
        data["content"] = strip_leading_title_plain(
            html_to_plain(doc.content), title)
    else:
        data["paragraphs"] = paragraphs(
            doc.content, mark_sync=mark_sync, title=title)
    return envelope(data)


def _visible_rundown_cols(api_scope):
    """栏目字典按 token 的串联单范围收敛；未限制时返回全部。"""
    return api_scope.filter_rundown_cols(RundownCol.objects.all())


def _visible_tags(api_scope):
    """标签字典按稿件范围收敛；未限制时返回全部。"""
    return api_scope.filter_tags(Tag.objects.all())


@api_endpoint(SCOPE_DOCS_READ)
def tags_list(request):
    """标签字典：供客户端做筛选下拉；只返回 id/name/kind。"""
    kind = opt_int_param(request, "kind")
    if kind is not None and kind not in (1, 2, 3, 4):
        raise ApiParamError("kind 只能是 1/2/3/4")
    qs = _visible_tags(request.api_scope)
    if kind is not None:
        qs = qs.filter(kind=kind)
    items = [
        {"id": row.id, "name": row.name or "", "kind": int(row.kind or 0)}
        for row in qs.order_by("kind", "id")
    ]
    return envelope({"items": items})


@api_endpoint(SCOPE_RUNDOWNS_READ)
def rundown_cols(request):
    """栏目字典：只返回 id/name/sortno，不暴露模板映射。"""
    rows = _visible_rundown_cols(request.api_scope).order_by("sortno", "id")
    items = [
        {"id": row.id, "name": row.name or "", "sortno": int(row.sortno or 0)}
        for row in rows
    ]
    return envelope({"items": items})


@api_endpoint(SCOPE_RUNDOWNS_READ)
def rundowns_list(request):
    page = int_param(request, "page", 1, minimum=1)
    page_size = int_param(
        request, "page_size", PAGE_SIZE_DEFAULT, minimum=1, maximum=PAGE_SIZE_MAX
    )

    qs = request.api_scope.filter_rundowns(Rundown.objects.all())
    date_from = date_param(request, "rdate_from")
    date_to = date_param(request, "rdate_to")
    if date_from:
        qs = qs.filter(rdate__gte=date_from)
    if date_to:
        qs = qs.filter(rdate__lte=date_to)

    col = (request.GET.get("col") or "").strip()[:50]
    if col:
        qs = qs.filter(column_service.rundown_column_q(col))

    status = opt_int_param(request, "status")
    if status is not None:
        qs = qs.filter(status=status)

    owner = (request.GET.get("owner") or "").strip()[:20]
    if owner:
        qs = qs.filter(owner_name__icontains=owner)

    kw = (request.GET.get("kw") or "").strip()[:50]
    if kw:
        qs = qs.filter(
            Q(title__icontains=kw)
            | Q(colname__icontains=kw)
            | Q(column__name__icontains=kw)
        )

    qs = qs.order_by("-rdate", "-id")
    total = qs.count()
    offset = (page - 1) * page_size
    rows = list(qs.select_related("column")[offset:offset + page_size])
    counts = rd_common._item_counts([row.id for row in rows])
    items = [
        {
            "id": row.id,
            "rdate": fmt_date(row.rdate),
            "title": row.title or "",
            "status": int(row.status or 0),
            "status_key": rd_common.RUNDOWN_STATUS_KEYS.get(int(row.status or 0), "draft"),
            "locked": bool(row.locked),
            "colname": column_service.rundown_column_name(row),
            "columns": (
                [column_service.rundown_column_name(row)]
                if column_service.rundown_column_name(row) else []
            ),
            "owner": row.owner_name or "",
            "item_count": counts.get(row.id, 0),
            "updated_at": fmt_datetime(row.mod_time or row.create_time),
            "detail_url": reverse("api_v1:rundown_detail", args=[row.id]),
        }
        for row in rows
    ]
    return envelope(
        {"items": items},
        meta={
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": (total + page_size - 1) // page_size,
        },
    )


@api_endpoint(SCOPE_RUNDOWNS_READ)
def rundown_detail(request, rundown_id: int):
    rundown = get_object_or_404(
        request.api_scope.filter_rundowns(Rundown.objects.all()), pk=rundown_id
    )
    rows = rd_common._item_rows(rundown)
    doc_ids = [row["doc_id"] for row in rows if row["doc_id"]]
    live_map = rd_common._doc_live_map(doc_ids) if doc_ids else {}
    items = []
    for row in rows:
        live = live_map.get(row["doc_id"]) if row["doc_id"] else None
        items.append({
            "id": row["id"],
            "sortno": row["sortno"],
            "item_type": row["item_type"],
            "doc_id": row["doc_id"],
            "colname": row["colname"],
            "columns": [row["colname"]] if row["colname"] else [],
            "replay_of_id": row.get("replay_of_id") or 0,
            "title": row["title"],
            "display_title": row["title"],
            "reporter": row["reporter"],
            "duration": row["duration"],
            "planned_duration_seconds": row["planned_duration_seconds"],
            "source": row["source"],
            "remark": row["remark"],
            "updated_at": row["updated_at"],
            "doc": (
                {
                    "id": row["doc_id"],
                    "title": live["title"],
                    "status": live["status"],
                    "status_text": live["status_text"],
                    "review_stale": live["review_stale"],
                    "deleted": live["deleted"],
                }
                if live else None
            ),
        })
    return envelope(
        {
            "id": rundown.id,
            "rdate": fmt_date(rundown.rdate),
            "title": rundown.title or "",
            "status": int(rundown.status or 0),
            "status_key": rd_common.RUNDOWN_STATUS_KEYS.get(int(rundown.status or 0), "draft"),
            "locked": bool(rundown.locked),
            "colname": column_service.rundown_column_name(rundown),
            "columns": (
                [column_service.rundown_column_name(rundown)]
                if column_service.rundown_column_name(rundown) else []
            ),
            "owner": rundown.owner_name or "",
            "remark": rundown.remark or "",
            "updated_at": fmt_datetime(rundown.mod_time or rundown.create_time),
            "items": items,
        }
    )


def _deprecated_alias(request, response):
    """旧 `/api/v1/wechat/*` 兼容路径在响应头标记弃用。"""
    if request.path.startswith("/api/v1/wechat/"):
        response["Deprecation"] = "true"
    return response


@api_endpoint(SCOPE_DOCS_READ)
def themes_list(request):
    """编发主题列表：只返回展示字段，样式编译仍在服务端。"""
    return _deprecated_alias(request, envelope({
        "items": [
            {
                "key": row["slug"],
                "label": row["label"],
                "builtin": bool(row["builtin"]),
                "description": row.get("description", ""),
                "basis": row.get("basis", ""),
                "summary": row.get("summary", ""),
                "accent": row.get("accent", ""),
            }
            for row in wechat_themes.options()
        ]
    }))


@api_endpoint(SCOPE_DOCS_READ, SCOPE_DOCS_TEXT, methods=("POST",))
def render_doc(request):
    """编发渲染端点：按稿件 + 主题 + 过滤参数返回内联样式 HTML。"""
    raw_id = (request.POST.get("doc_id") or "").strip()
    try:
        doc_id = int(raw_id)
    except (TypeError, ValueError) as exc:
        raise ApiParamError("doc_id 必须是正整数") from exc
    if doc_id <= 0:
        raise ApiParamError("doc_id 必须是正整数")

    doc = _doc_or_404(doc_id, False, request.api_scope)
    content = htmlsan.clean(doc.content or "")
    if len(content) > 200_000:
        raise ApiParamError("正文过长，无法渲染")

    exclude_roles: list[str] = []
    for chunk in request.POST.getlist("exclude_roles"):
        for role in str(chunk or "").split(","):
            role = role.strip()
            if not role:
                continue
            if role not in wechat_output.ROLE_SLOTS:
                raise ApiParamError("exclude_roles 含未知角色：%s" % role)
            if role not in exclude_roles:
                exclude_roles.append(role)

    theme_key = (request.POST.get("theme") or "").strip()
    style, manual = wechat_themes.resolve(theme_key, doc)
    strip_markers = (request.POST.get("strip") or "1") != "0"
    info_mode = (
        (request.POST.get("info_mode") or wechat_output.INFO_SPEAKER)
        .strip()
        .lower()
    )
    if info_mode not in wechat_output.INFO_MODES:
        raise ApiParamError("info_mode 只能是 speaker 或 content")
    raw_block_styles = request.POST.get("block_styles")
    block_styles: dict[str, str] = {}
    if raw_block_styles not in (None, ""):
        if len(raw_block_styles) > 20000:
            raise ApiParamError("block_styles 内容过大")
        try:
            parsed = json.loads(raw_block_styles)
        except ValueError as exc:
            raise ApiParamError("block_styles 需为 JSON 对象") from exc
        if not isinstance(parsed, dict):
            raise ApiParamError("block_styles 需为 JSON 对象")
        if len(parsed) > wechat_output.MAX_BLOCK_STYLES:
            raise ApiParamError(
                "block_styles 最多 %d 项" % wechat_output.MAX_BLOCK_STYLES
            )
        catalog_keys = {
            item["key"]
            for item in wechat_output.style_catalog(
                style["base"], markers=style.get("markers") or {},
                tokens=style.get("tokens") or {}, elements=style.get("elements") or {},
                base_styles=style.get("base_styles"), components=style.get("components"),
            )
        }
        for block_id, style_key in parsed.items():
            if (
                not isinstance(block_id, str)
                or not wechat_output.BLOCK_ID_PATTERN.match(block_id)
            ):
                raise ApiParamError("block_styles 的段落块标识无效")
            if not isinstance(style_key, str) or style_key not in catalog_keys:
                raise ApiParamError("block_styles 含未知样式")
            block_styles[block_id] = style_key
    raw_exclude_blocks = request.POST.get("exclude_blocks")
    exclude_blocks: list[str] = []
    if raw_exclude_blocks not in (None, ""):
        if len(raw_exclude_blocks) > 20000:
            raise ApiParamError("exclude_blocks 内容过大")
        try:
            parsed_exclude = json.loads(raw_exclude_blocks)
        except ValueError as exc:
            raise ApiParamError("exclude_blocks 需为 JSON 数组") from exc
        if not isinstance(parsed_exclude, list):
            raise ApiParamError("exclude_blocks 需为 JSON 数组")
        if len(parsed_exclude) > wechat_output.MAX_BLOCK_STYLES:
            raise ApiParamError(
                "exclude_blocks 最多 %d 项" % wechat_output.MAX_BLOCK_STYLES
            )
        seen_block_ids: set[str] = set()
        for block_id in parsed_exclude:
            if (
                not isinstance(block_id, str)
                or not wechat_output.BLOCK_ID_PATTERN.match(block_id)
            ):
                raise ApiParamError("exclude_blocks 的段落块标识无效")
            if block_id not in seen_block_ids:
                seen_block_ids.add(block_id)
                exclude_blocks.append(block_id)
    result = wechat_output.render_preview(
        doc.title or "",
        content,
        style["base"],
        tokens=style.get("tokens") or {},
        elements=style.get("elements") or {},
        markers=style.get("markers") or {},
        base_styles=style.get("base_styles"),
        components=style.get("components"),
        decorations=style.get("decorations"),
        strip_markers=strip_markers,
        info_mode=info_mode,
        exclude_roles=exclude_roles,
        block_styles=block_styles,
        exclude_blocks=exclude_blocks,
        label=style["label"],
    )
    if block_styles or exclude_blocks:
        block_ids = {block["id"] for block in result.get("blocks", [])}
        if (
            any(block_id not in block_ids for block_id in block_styles)
            or any(block_id not in block_ids for block_id in exclude_blocks)
        ):
            raise ApiParamError("block_styles 或 exclude_blocks 含未知段落块")
    return _deprecated_alias(request, envelope({
        "title": doc.title or "",
        "body_html": result["body_html"],
        "theme": {
            "key": style["key"],
            "label": style["label"],
            "manual": bool(manual),
            "description": style.get("description", ""),
            "summary": style.get("summary", ""),
            "basis": style.get("basis", ""),
            "accent": style.get("accent", ""),
        },
        "source": {
            "id": doc.id,
            "title": doc.title or "",
            "ver": int(doc.ver or 1),
            "updated_at": fmt_datetime(doc.modtime or doc.submitted_at),
        },
        "blocks": result.get("blocks", []),
        "style_catalog": result.get("style_catalog", []),
        "components": result.get("components", {}),
        "stats": {
            "image_count": result["image_count"],
            "table_count": result["table_count"],
            "link_count": result["link_count"],
            "marker_count": result["marker_count"],
            "marker_stripped": result["marker_stripped"],
            "duplicate_title_removed": result.get("duplicate_title_removed", 0),
            "empty": result["empty"],
            "block_count": len(result.get("blocks", [])),
            "manual_style_count": result.get("manual_style_count", 0),
            "hidden_block_count": result.get("hidden_block_count", 0),
        },
    }))
