"""API v1 只读端点：稿件列表/详情/正文、串联单、审播单。

口径按契约 v0 与 2026-11-06 拍板：
- 同期声：段首 `【同期声】` 及常见变体，`kind=sync`；
- 可见范围：token 不绑定个人，默认「全站未删除」；
- 删除同步：`include_deleted=1` 时返回回收站稿件与 `deleted_at`。
"""

from __future__ import annotations

import hashlib

from datetime import datetime, time, timedelta

from django.db.models.functions import Coalesce
from django.http import Http404
from django.urls import reverse

from core import docform_common, doclist, htmlsan, rd_common
from core.api import (
    SCOPE_DOCFORMS_READ,
    SCOPE_DOCS_READ,
    SCOPE_DOCS_TEXT,
    SCOPE_RUNDOWNS_READ,
)
from core.api.auth import api_endpoint
from core.api.http import (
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
from core.models import Doc, DocTag, OAUser, Rundown
from core.tagconfig import platform_cfg

PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 100


def _doc_queryset(include_deleted: bool):
    qs = Doc.objects.all()
    if not include_deleted:
        qs = qs.filter(deleted_at__isnull=True)
    return qs


def _doc_or_404(doc_id: int, include_deleted: bool = False) -> Doc:
    doc = _doc_queryset(include_deleted).filter(pk=doc_id).first()
    if doc is None:
        raise Http404
    return doc


def _etag(doc: Doc) -> str:
    stamp = "%s|%s|%s" % (doc.id, doc.ver or 1, fmt_datetime(doc.modtime or doc.DocData))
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
    ids = {int(doc.Reporter) for doc in docs if doc.Reporter}
    return dict(OAUser.objects.filter(id__in=ids).values_list("id", "username"))


def _doc_item(doc: Doc, tags: dict[int, list[dict]], names: dict[int, str]) -> dict:
    return {
        "id": doc.id,
        "title": doc.DocTitle or "",
        "gjdata": fmt_date(doc.gjdata),
        "status": int(doc.status or 0),
        "type": int(doc.type or 0),
        "reporter": {
            "id": int(doc.Reporter or 0),
            "name": names.get(int(doc.Reporter or 0), ""),
        },
        "tags": tags.get(doc.id, []),
        "ver": int(doc.ver or 1),
        "updated_at": fmt_datetime(doc.modtime or doc.DocData),
        "deleted_at": fmt_datetime(doc.deleted_at) or None,
        "content_url": reverse("api_v1:doc_content", args=[doc.id]),
    }


def _apply_filters(qs, request):
    status = opt_int_param(request, "status")
    if status is not None:
        if status not in (0, 1, 2):
            raise ApiParamError("status 只能是 0/1/2")
        qs = qs.filter(status=status)

    doc_type = opt_int_param(request, "type")
    if doc_type is not None:
        if doc_type not in (0, 1):
            raise ApiParamError("type 只能是 0/1")
        qs = qs.filter(type=doc_type)

    reporter = opt_int_param(request, "reporter")
    if reporter is not None:
        if reporter <= 0:
            raise ApiParamError("reporter 必须是正整数")
        qs = qs.filter(Reporter=reporter)

    tag = opt_int_param(request, "tag")
    if tag is not None:
        if tag <= 0:
            raise ApiParamError("tag 必须是正整数")
        qs = qs.filter(id__in=DocTag.objects.filter(tag_id=tag).values("doc_id"))

    date_from = date_param(request, "gjdata_from")
    date_to = date_param(request, "gjdata_to")
    if date_from:
        qs = qs.filter(gjdata__gte=datetime.combine(date_from, time.min))
    if date_to:
        # 闭区间含当天：用「小于次日 0 点」，仍可走 gjdata 索引
        qs = qs.filter(gjdata__lt=datetime.combine(date_to + timedelta(days=1), time.min))
    return qs


@api_endpoint(SCOPE_DOCS_READ)
def docs_list(request):
    page = int_param(request, "page", 1, minimum=1)
    page_size = int_param(
        request, "page_size", PAGE_SIZE_DEFAULT, minimum=1, maximum=PAGE_SIZE_MAX
    )
    include_deleted = (request.GET.get("include_deleted") or "").strip() == "1"
    updated_since = datetime_param(request, "updated_since")

    qs = _doc_queryset(include_deleted).defer("DocContent", "DocPlain")
    qs = _apply_filters(qs, request)
    if updated_since:
        # 历史稿件的 modtime 可能为空；用 DocData 兜底，否则旧稿永远进不了增量
        qs = qs.annotate(updated_at=Coalesce("modtime", "DocData"))
        qs = qs.filter(updated_at__gte=updated_since)
        qs = qs.order_by("updated_at", "id")
    else:
        qs = qs.order_by("id")

    total = qs.count()
    offset = (page - 1) * page_size
    docs = list(qs[offset:offset + page_size])
    tags = _tag_items([doc.id for doc in docs])
    names = _reporter_names(docs)
    items = [_doc_item(doc, tags, names) for doc in docs]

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
    include_deleted = (request.GET.get("include_deleted") or "").strip() == "1"
    doc = _doc_or_404(doc_id, include_deleted)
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
    include_deleted = (request.GET.get("include_deleted") or "").strip() == "1"
    mark_sync = (request.GET.get("sync") or "1") != "0"
    doc = _doc_or_404(doc_id, include_deleted)

    data = {"id": doc.id, "ver": int(doc.ver or 1), "format": fmt}
    if fmt == "html":
        data["content"] = htmlsan.clean(doc.DocContent or "")
    elif fmt == "plain":
        data["content"] = html_to_plain(doc.DocContent)
    else:
        data["paragraphs"] = paragraphs(doc.DocContent, mark_sync=mark_sync)
    return envelope(data)


@api_endpoint(SCOPE_RUNDOWNS_READ)
def rundown_detail(request, rundown_id: int):
    rundown = Rundown.objects.filter(pk=rundown_id).first()
    if rundown is None:
        raise Http404
    return envelope(
        {
            "id": rundown.id,
            "rdate": fmt_date(rundown.rdate),
            "title": rundown.title or "",
            "status": int(rundown.status or 0),
            "colname": rundown.colname or "",
            "items": rd_common._item_rows(rundown),
        }
    )


@api_endpoint(SCOPE_DOCFORMS_READ)
def docform_detail(request, doc_id: int):
    doc = _doc_or_404(doc_id)
    tpl_id = opt_int_param(request, "tpl") or 0
    # 与打印页同源：直接复用模板装载与取值逻辑，避免两套版式口径漂移
    tpl = docform_common._template_for(tpl_id)
    payload = docform_common._build_doc_payload(doc, tpl, platform_cfg())
    rows = [
        {
            "height": row["height"],
            "cells": [
                {
                    "label": cell["label"],
                    "value": cell["value"],
                    "colspan": cell["colspan"],
                    "html": cell["html"],
                }
                for cell in row["cells"]
            ],
        }
        for row in payload["rows"]
    ]
    return envelope(
        {
            "doc_id": doc.id,
            "tpl": tpl,
            "head": payload["head"],
            "rows": rows,
            "grid_cols": payload["grid_cols"],
        }
    )
