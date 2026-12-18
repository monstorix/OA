"""稿件集合（审播单）公共数据层：稿件取值与标签解析。

供 `docform_output`（打印/导出）使用；本模块不依赖任何输出引擎或模板存储。
"""

from __future__ import annotations

import re

from django.db import connection

from core import htmlsan, rbac
from core.common import prefix_text, to_int
from core.decorators import require_perm
from core.models import Doc, OAUser
from core.output.xml_text import xml_text

TAG_RE = re.compile(r"<[^>]+>")


def _editor_guard(request):
    """审播单输出：需要 docform.use。

    旧组可能只授过已停用的 docform.meta（当时就是输出守门权限），
    继续兼容，避免升级后突然无法打印/导出。
    """
    if rbac.has_perm(request.user, "docform.use") or rbac.has_perm(
            request.user, "docform.meta"):
        return None
    return require_perm(request, "docform.use")


def _doc_tags(doc_id: int) -> tuple[str, list[str]]:
    type_name = ""
    columns: list[str] = []
    with connection.cursor() as cur:
        cur.execute(
            "SELECT t.id, t.name, t.kind FROM doc_tags dt INNER JOIN tags t ON t.id = dt.tags_id "
            "WHERE dt.doc_id=%s ORDER BY t.kind, t.id",
            [doc_id],
        )
        for _tag_id, name, kind in cur.fetchall():
            kind = to_int(kind, 3)
            if kind == 2 and not type_name:
                type_name = name or ""
            elif kind != 1:
                columns.append(name or "")
    return type_name, columns


def _doc_values(
    doc: Doc,
    title_prefix: str,
    with_content: bool = True,
) -> dict[str, str]:
    from core import platforms as platform_service

    main_id = doc.Reporter or 0
    main_name = OAUser.objects.filter(pk=main_id).values_list("username", flat=True).first() or ""
    cos: list[str] = []
    if doc.Reporter:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT dr.user_id, u.username FROM doc_reporters dr "
                "INNER JOIN oauser u ON u.id = dr.user_id "
                "WHERE dr.doc_id=%s AND dr.user_id <> %s ORDER BY dr.user_id",
                [doc.id, doc.Reporter],
            )
            for _uid, name in cur.fetchall():
                if name:
                    cos.append(name)
    else:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT dr.user_id, u.username FROM doc_reporters dr "
                "INNER JOIN oauser u ON u.id = dr.user_id "
                "WHERE dr.doc_id=%s ORDER BY dr.user_id",
                [doc.id],
            )
            for _uid, name in cur.fetchall():
                if name:
                    cos.append(name)

    reporter = "、".join([name for name in [main_name, *cos] if name])
    platform = platform_service.platform_for_doc(doc.type)
    type_tag, col_tags = _doc_tags(doc.id)
    prefix = prefix_text(
        title_prefix, platform["name"], type_tag, "、".join(col_tags)
    )
    title_show = prefix + (doc.DocTitle or "")
    tag_values = [name for name in [type_tag, *col_tags] if name]
    status = to_int(doc.status, 0)
    status_text = {1: "已通过", 2: "未通过"}.get(status, "未审")
    return {
        # 这些值会直接写入 DOCX/XLSX；旧库残留的控制字符在此统一收敛，
        # 避免单条脏数据让整份审播单导出/打印失败。
        "title": xml_text(title_show),
        "title_raw": xml_text(doc.DocTitle or ""),
        "reporter": xml_text(reporter),
        "gjdata": doc.gjdata.strftime("%Y-%m-%d") if doc.gjdata else "",
        "doctype": platform_service.doctype_label(platform),
        "platform_code": platform["code"],
        "platform_name": platform["name"],
        "tags": xml_text("、".join(tag_values)),
        "status": status_text,
        "docid": f"#{doc.id}",
        # 校订表只需要可打印元数据；正文可能很大，按需才读取与清洗
        "content": xml_text(htmlsan.clean(doc.DocContent or "")) if with_content else "",
    }


def _load_docs(ids: list[int]) -> list[Doc]:
    if not ids:
        return []
    found = {doc.id: doc for doc in Doc.objects.filter(id__in=ids)}
    return [found[doc_id] for doc_id in ids if doc_id in found]
