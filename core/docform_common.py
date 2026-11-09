"""稿件集合（审播单）公共数据层：稿件取值与格式校验。

`docform_views`（拣选与元数据修改）与 `docform_output`（打印/导出）共用这一层，
让输出模块不反向依赖视图模块；本模块不依赖任何输出引擎或模板存储。
"""

from __future__ import annotations

import re
from datetime import date

from django.db import connection

from core import htmlsan
from core.common import DATE_RE, prefix_text, to_int
from core.decorators import require_perm
from core.models import Doc, OAUser

TAG_RE = re.compile(r"<[^>]+>")


def _parse_digits(raw) -> int:
    text = str(raw or "").strip()
    if not text or len(text) > 9 or not text.isdigit():
        return -1
    return int(text)


def _parse_date_strict(raw) -> date | None:
    text = str(raw or "").strip()
    match = DATE_RE.match(text)
    if not match:
        return None
    try:
        return date(*(int(x) for x in match.groups()))
    except ValueError:
        return None


def _editor_guard(request):
    """审播单打印页的元数据修改：需要 docform.meta 权限。"""
    return require_perm(request, "docform.meta")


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
    platform_names: dict[int, str],
) -> dict[str, str]:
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
    doc_type = 1 if to_int(doc.type, 0) == 1 else 0
    type_tag, col_tags = _doc_tags(doc.id)
    prefix = prefix_text(title_prefix, platform_names[doc_type], type_tag, "、".join(col_tags))
    title_show = prefix + (doc.DocTitle or "")
    tag_values = [name for name in [type_tag, *col_tags] if name]
    status = to_int(doc.status, 0)
    status_text = {1: "已通过", 2: "未通过"}.get(status, "未审")
    return {
        "title": title_show,
        "title_raw": doc.DocTitle or "",
        "reporter": reporter,
        "gjdata": doc.gjdata.strftime("%Y-%m-%d") if doc.gjdata else "",
        "doctype": "新媒体稿件" if doc_type == 1 else "标准稿件",
        "tags": "、".join(tag_values),
        "status": status_text,
        "docid": f"#{doc.id}",
        "content": htmlsan.clean(doc.DocContent or ""),
    }


def _load_docs(ids: list[int]) -> list[Doc]:
    if not ids:
        return []
    found = {doc.id: doc for doc in Doc.objects.filter(id__in=ids)}
    return [found[doc_id] for doc_id in ids if doc_id in found]
