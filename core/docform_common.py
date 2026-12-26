"""稿件集合（审播单）公共数据层：稿件取值与标签解析。

供 `docform_output`（打印/导出）使用；本模块不依赖任何输出引擎或模板存储。
"""

from __future__ import annotations

import re

from core import htmlsan, rbac
from core import scope as doc_scope
from core.common import prefix_text, to_int
from core.decorators import require_perm
from core.models import Doc, DocReporter, DocTag, OAUser
from core.output.xml_text import xml_text

TAG_RE = re.compile(r"<[^>]+>")


def _editor_guard(request):
    """审播单输出：需要 docform.use（旧 docform.meta 已由迁移 0033 退役）。"""
    return require_perm(request, "docform.use")


def _doc_tags(doc_id: int) -> tuple[str, list[str]]:
    type_name = ""
    columns: list[str] = []
    specials: list[str] = []
    links = (
        DocTag.objects.filter(doc_id=doc_id)
        .select_related("tag")
        .order_by("tag__kind", "tag__id")
    )
    for link in links:
        tag = link.tag
        kind = to_int(tag.kind, 3)
        if kind == 2 and not type_name:
            type_name = tag.name or ""
        elif kind == 4:
            columns.append(tag.name or "")
        elif kind == 3:
            specials.append(tag.name or "")
    return type_name, columns or specials


def _doc_values(
    doc: Doc,
    title_prefix: str,
    with_content: bool = True,
    snapshot=None,
) -> dict[str, str]:
    from core import platforms as platform_service
    from core import review as review_service

    main_id = doc.reporter_id or 0
    main_name = OAUser.objects.filter(pk=main_id).values_list("username", flat=True).first() or ""
    reporters = DocReporter.objects.filter(doc_id=doc.id)
    if doc.reporter_id:
        reporters = reporters.exclude(user_id=doc.reporter_id)
    cos = [
        link.user.username
        for link in reporters.select_related("user").order_by("user_id")
        if link.user and link.user.username
    ]

    reporter = "、".join([name for name in [main_name, *cos] if name])
    platform = platform_service.platform_for_doc(doc.platform)
    type_tag, col_tags = _doc_tags(doc.id)
    prefix = prefix_text(
        title_prefix, platform["name"], type_tag, "、".join(col_tags)
    )
    title_show = prefix + (doc.title or "")
    tag_values = [name for name in [type_tag, *col_tags] if name]
    status_text = review_service.basic_state(doc, snapshot)["status_text"]
    return {
        # 这些值会直接写入 DOCX/XLSX；旧库残留的控制字符在此统一收敛，
        # 避免单条脏数据让整份审播单导出/打印失败。
        "title": xml_text(title_show),
        "title_raw": xml_text(doc.title or ""),
        "reporter": xml_text(reporter),
        "gjdata": doc.play_at.strftime("%Y-%m-%d") if doc.play_at else "",
        "doctype": platform_service.doctype_label(platform),
        "platform_code": platform["code"],
        "platform_name": platform["name"],
        "tags": xml_text("、".join(tag_values)),
        "status": status_text,
        "docid": f"#{doc.id}",
        # 校订表只需要可打印元数据；正文可能很大，按需才读取与清洗
        "content": xml_text(htmlsan.clean(doc.content or "")) if with_content else "",
    }


def _load_docs(ids: list[int], user=None) -> list[Doc]:
    if not ids:
        return []
    queryset = Doc.objects.filter(id__in=ids, deleted_at__isnull=True).select_related("platform")
    if user is not None:
        queryset = queryset.filter(doc_scope.filter_q(user))
    found = {doc.id: doc for doc in queryset}
    return [found[doc_id] for doc_id in ids if doc_id in found]
