"""稿件集合（审播单）公共数据层：模板装载、稿件取值、打印载荷。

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
from core.models import Doc, DocformTpl, OAUser
from core.siteconfig import site_name
from core.tpldefault import get_default_id

FORM_KEYS = {"title", "reporter", "gjdata", "doctype", "tags", "status", "docid", "content", "blank"}
DEFAULT_ROWDEF = (
    "稿件标题|title\n"
    "来源（记者）|reporter;播出时间|gjdata\n"
    "初审人|blank\n"
    "复审人|blank\n"
    "终审人|blank\n"
    "播音|blank;备注|blank"
)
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
    """审播单打印页的就地编辑/元数据修改：需要 docform.meta 权限。"""
    return require_perm(request, "docform.meta")


def _template_payload(tpl: DocformTpl | None) -> dict:
    if tpl is None:
        return {
            "id": 0,
            "name": "审播单（默认）",
            "headtext": "{sitename} 审播单",
            "rowdef": DEFAULT_ROWDEF,
            "paper": 0,
            "headprefix": 0,
            "titleprefix": "{type}{col}",
            "remark": "",
        }
    return {
        "id": tpl.id,
        "name": tpl.name or "",
        "headtext": tpl.headtext or "",
        "rowdef": tpl.rowdef or DEFAULT_ROWDEF,
        "paper": 1 if (tpl.paper or 0) == 1 else 0,
        "headprefix": 1 if (tpl.headprefix or 0) == 1 else 0,
        "titleprefix": tpl.titleprefix or "{type}{col}",
        "remark": tpl.remark or "",
    }


def _template_for(tpl_id: int) -> dict:
    tpl = DocformTpl.objects.filter(pk=tpl_id).first() if tpl_id > 0 else None
    if tpl is None:
        # 未指定模板 → 用「设为默认」的那套；没有再回退到第一条
        default_id = get_default_id("docform")
        tpl = DocformTpl.objects.filter(pk=default_id).first() if default_id else None
    if tpl is None:
        tpl = DocformTpl.objects.order_by("id").first()
    return _template_payload(tpl)


def _doc_tags(doc_id: int) -> tuple[str, int, list[str], list[int]]:
    type_name = ""
    type_id = 0
    columns: list[str] = []
    column_ids: list[int] = []
    with connection.cursor() as cur:
        cur.execute(
            "SELECT t.id, t.name, t.kind FROM doc_tags dt INNER JOIN tags t ON t.id = dt.tags_id "
            "WHERE dt.doc_id=%s ORDER BY t.kind, t.id",
            [doc_id],
        )
        for tag_id, name, kind in cur.fetchall():
            kind = to_int(kind, 3)
            if kind == 2 and not type_name:
                type_name = name or ""
                type_id = int(tag_id)
            elif kind != 1:
                columns.append(name or "")
                column_ids.append(int(tag_id))
    return type_name, type_id, columns, column_ids


def _doc_values(
    doc: Doc,
    tpl: dict,
    platform_names: dict[int, str],
) -> dict[str, str]:
    main_id = doc.Reporter or 0
    main_name = OAUser.objects.filter(pk=main_id).values_list("username", flat=True).first() or ""
    cos: list[str] = []
    coop_ids: list[int] = []
    if doc.Reporter:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT dr.user_id, u.username FROM doc_reporters dr "
                "INNER JOIN oauser u ON u.id = dr.user_id "
                "WHERE dr.doc_id=%s AND dr.user_id <> %s ORDER BY dr.user_id",
                [doc.id, doc.Reporter],
            )
            for uid, name in cur.fetchall():
                coop_ids.append(int(uid))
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
            for uid, name in cur.fetchall():
                coop_ids.append(int(uid))
                if name:
                    cos.append(name)

    reporter = "、".join([name for name in [main_name, *cos] if name])
    doc_type = 1 if to_int(doc.type, 0) == 1 else 0
    type_tag, type_id, col_tags, col_ids = _doc_tags(doc.id)
    prefix = prefix_text(tpl["titleprefix"], platform_names[doc_type], type_tag, "、".join(col_tags))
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
        "rep_uid": doc.Reporter or 0,
        "rep_main": main_name,
        "rep_sub_ids": ",".join(str(uid) for uid in coop_ids),
        "tag_ids": ",".join(str(tag_id) for tag_id in [type_id, *col_ids] if tag_id),
    }


def _head_line(tpl: dict, values: dict[str, str]) -> str:
    text = tpl["headtext"] or "{sitename} 审播单"
    title = values["title"] if tpl["headprefix"] == 1 else values["title_raw"]
    return (
        text.replace("{sitename}", site_name())
        .replace("{date}", values["gjdata"])
        .replace("{title}", title)
    )


def _row_height(key: str, pair_count: int) -> int:
    if key == "title":
        return 200
    if key == "blank":
        return 56 if pair_count == 1 else 52
    if key == "content":
        return 96
    return 40


def _build_doc_payload(doc: Doc, tpl: dict, platforms: dict[int, tuple[str, str]]) -> dict:
    values = _doc_values(doc, tpl, {k: v[0] for k, v in platforms.items()})
    parsed_lines = []
    max_pairs = 1
    for raw_line in tpl["rowdef"].splitlines():
        line = raw_line.strip()
        if not line:
            continue
        pairs = []
        for raw_pair in line.split(";"):
            part = raw_pair.strip()
            if not part:
                continue
            if "|" in part:
                label, key = part.split("|", 1)
                key = key.strip().lower()
                if key not in FORM_KEYS:
                    key = ""
            else:
                label, key = part, ""
            pairs.append({"label": label.strip(), "key": key})
        if pairs:
            parsed_lines.append(pairs)
            max_pairs = max(max_pairs, len(pairs))

    rows = []
    for pairs in parsed_lines:
        cells = []
        for index, pair in enumerate(pairs):
            key = pair["key"]
            value = values.get(key, "")
            colspan = 1
            if index == len(pairs) - 1 and len(pairs) < max_pairs:
                colspan = (max_pairs - len(pairs)) * 2 + 1
            cells.append(
                {
                    "label": pair["label"],
                    "value": value if key != "blank" else "",
                    "html": key == "content",
                    "colspan": colspan,
                    "editable": key in ("title", "gjdata", "status", "doctype", "reporter", "tags"),
                    "data_doc": doc.id,
                    "data_k": key,
                    "data_raw": values["title_raw"] if key == "title" else "",
                    "data_uid": str(values["rep_uid"]) if key == "reporter" else "",
                    "data_repmain": values["rep_main"] if key == "reporter" else "",
                    "data_subs": values["rep_sub_ids"] if key == "reporter" else "",
                    "data_tids": values["tag_ids"] if key == "tags" else "",
                }
            )
        rows.append({"height": max(_row_height(pair["key"], len(pairs)) for pair in pairs), "cells": cells})

    return {
        "head": _head_line(tpl, values),
        "rows": rows,
        "grid_cols": max_pairs * 2,
    }


def _load_docs(ids: list[int]) -> list[Doc]:
    if not ids:
        return []
    found = {doc.id: doc for doc in Doc.objects.filter(id__in=ids)}
    return [found[doc_id] for doc_id in ids if doc_id in found]


def _pages(payloads: list[dict]) -> list[dict]:
    pages = []
    index = 0
    while index < len(payloads):
        pages.append({"a": payloads[index], "b": payloads[index + 1] if index + 1 < len(payloads) else None})
        index += 2
    return pages



