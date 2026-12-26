"""跨数据源装配：把当前单据可关联的稿件/串联单整理成模板令牌。

装配只沿现有业务关系展开，不拼接无关数据：
- 串联单 -> 条目关联的稿件（``RundownItem.doc_id``）；
- 单篇稿件 -> 所在串联单（``RundownItem.doc_id`` 反查）。

业务导出模块把这里的结果并入 ``Source.header`` / ``Source.items``，渲染层只负责替换。
"""

from __future__ import annotations

from datetime import datetime

from core.doclist import (
    collaborator_map,
    fmt_datetime,
    fmt_play_date,
    tag_map,
)
from core.models import Doc, OAUser, Rundown, RundownItem
from core.siteconfig import site_name
from core import platforms as platform_service

WEEKDAY_NAMES = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def _tag_parts(tags: list[dict]) -> tuple[str, str]:
    type_name = ""
    columns: list[str] = []
    specials: list[str] = []
    for tag in tags:
        kind = int(tag.get("kind") or 3)
        name = tag.get("name") or ""
        if kind == 2 and not type_name:
            type_name = name
        elif kind == 4 and name:
            columns.append(name)
        elif kind == 3 and name:
            specials.append(name)
    return type_name, "、".join(columns or specials)


def _doc_meta(doc: Doc, users: dict[int, str], collabs: dict[int, dict],
              tags: dict[int, list[dict]], snapshot=None) -> dict[str, str]:
    from core import review as review_service

    platform = platform_service.platform_for_doc(doc.platform)
    main_name = users.get(doc.reporter_id, "")
    coops = list(collabs.get(doc.id, {}).get("names", []))
    reporter = "、".join([name for name in [main_name, *coops] if name])
    type_name, columns = _tag_parts(tags.get(doc.id, []))
    tags_text = "、".join([name for name in [type_name, columns] if name])
    gjdate = fmt_play_date(doc.play_at) or ""
    subdate = fmt_datetime(doc.submitted_at) or ""
    status = review_service.basic_state(doc, snapshot)["status_text"]
    return {
        "title": doc.title or "",
        "reporter": reporter,
        "gjdate": gjdate,
        "subdate": subdate,
        "doctype": platform_service.doctype_label(platform),
        "type": platform["name"],
        "tags": tags_text,
        "status": status,
        "docid": "#%d" % doc.id,
    }


def doc_meta_map(doc_ids) -> dict[int, dict[str, str]]:
    """批量取稿件的模板字段；空 id 或已删除稿件直接忽略。"""
    ids = sorted({int(value) for value in (doc_ids or []) if int(value or 0) > 0})
    if not ids:
        return {}
    docs = list(Doc.objects.filter(id__in=ids).select_related("platform"))
    users = dict(
        OAUser.objects.filter(id__in={doc.reporter_id for doc in docs if doc.reporter_id})
        .values_list("id", "username")
    )
    main_map = {doc.id: doc.reporter_id for doc in docs}
    collabs = collaborator_map(ids, main_map)
    tags = tag_map(ids)
    from core import review as review_service

    snapshot = review_service.load_snapshot()
    return {
        doc.id: _doc_meta(doc, users, collabs, tags, snapshot)
        for doc in docs
    }


def doc_header_tokens(doc: Doc) -> dict[str, str]:
    """主数据源为单篇稿件时的头部令牌（短令牌 + doc_* 别名）。"""
    meta = doc_meta_map([doc.id]).get(doc.id, {})
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    site = site_name()
    values = {
        "{sitename}": site,
        "{title}": meta.get("title", ""),
        "{reporter}": meta.get("reporter", ""),
        "{gjdate}": meta.get("gjdate", ""),
        "{date}": meta.get("gjdate", ""),
        "{subdate}": meta.get("subdate", ""),
        "{doctype}": meta.get("doctype", ""),
        "{type}": meta.get("type", ""),
        "{tags}": meta.get("tags", ""),
        "{status}": meta.get("status", ""),
        "{docid}": meta.get("docid", ""),
        "{generated_at}": generated,
    }
    values.update(doc_alias_tokens(meta, site=site, generated=generated))
    return values


def doc_alias_tokens(meta: dict[str, str], site: str = "", generated: str = "") -> dict[str, str]:
    site = site or site_name()
    generated = generated or datetime.now().strftime("%Y-%m-%d %H:%M")
    return {
        "{doc_sitename}": site,
        "{doc_title}": meta.get("title", ""),
        "{doc_reporter}": meta.get("reporter", ""),
        "{doc_gjdate}": meta.get("gjdate", ""),
        "{doc_date}": meta.get("gjdate", ""),
        "{doc_subdate}": meta.get("subdate", ""),
        "{doc_doctype}": meta.get("doctype", ""),
        "{doc_type}": meta.get("type", ""),
        "{doc_tags}": meta.get("tags", ""),
        "{doc_status}": meta.get("status", ""),
        "{doc_id}": meta.get("docid", ""),
        "{doc_generated_at}": generated,
    }


def doc_item_tokens(meta: dict[str, str]) -> dict[str, str]:
    """串联单/稿件集合条目里可用的关联稿件令牌。"""
    return {
        "{i_doc_id}": meta.get("docid", ""),
        "{i_doc_title}": meta.get("title", ""),
        "{i_doc_reporter}": meta.get("reporter", ""),
        "{i_doc_gjdate}": meta.get("gjdate", ""),
        "{i_doc_subdate}": meta.get("subdate", ""),
        "{i_doc_doctype}": meta.get("doctype", ""),
        "{i_doc_type}": meta.get("type", ""),
        "{i_doc_tags}": meta.get("tags", ""),
        "{i_doc_status}": meta.get("status", ""),
    }


def linked_doc_summary(doc_ids) -> dict[str, str]:
    metas = doc_meta_map(doc_ids)
    reporters: list[str] = []
    tags: list[str] = []
    for meta in metas.values():
        for name in (meta.get("reporter") or "").split("、"):
            if name and name not in reporters:
                reporters.append(name)
        for name in (meta.get("tags") or "").split("、"):
            if name and name not in tags:
                tags.append(name)
    return {
        "{doc_count}": str(len(metas)),
        "{doc_reporters}": "、".join(reporters),
        "{doc_tags}": "、".join(tags),
    }


def related_rundown_map(doc_ids) -> tuple[dict[int, list[dict[str, str]]], dict[int, dict[str, str]]]:
    """批量反查稿件所在串联单；返回 (条目令牌映射, 头部聚合映射)。"""
    ids = sorted({int(value) for value in (doc_ids or []) if int(value or 0) > 0})
    if not ids:
        return {}, {}
    items = list(
        RundownItem.objects.filter(doc_id__in=ids)
        .order_by("rundown_id", "sortno", "id")
    )
    rundown_ids = {item.rundown_id for item in items}
    rundowns = {row.id: row for row in Rundown.objects.filter(id__in=rundown_ids)}
    rows_map: dict[int, list[dict[str, str]]] = {}
    summary_map: dict[int, dict[str, str]] = {}
    for item in items:
        rundown = rundowns.get(item.rundown_id)
        if rundown is None:
            continue
        date_text = rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else ""
        weekday = WEEKDAY_NAMES[rundown.rdate.weekday()] if rundown.rdate else ""
        row = {
            "{i_rd_id}": "#%d" % rundown.id,
            "{i_rd_date}": date_text,
            "{i_rd_weekday}": weekday,
            "{i_rd_title}": rundown.title or "",
            "{i_rd_col}": rundown.colname or "",
            "{i_rd_item_seq}": str(item.sortno),
            "{i_rd_item_title}": item.title or "",
            "{i_rd_item_reporter}": item.reporter or "",
            "{i_rd_item_duration}": item.duration or "",
        }
        rows_map.setdefault(int(item.doc_id), []).append(row)
        summary = summary_map.setdefault(int(item.doc_id), {
            "titles": [], "dates": [], "count": 0,
        })
        summary["count"] += 1
        if rundown.title and rundown.title not in summary["titles"]:
            summary["titles"].append(rundown.title)
        if date_text and date_text not in summary["dates"]:
            summary["dates"].append(date_text)
    result_summary = {
        doc_id: {
            "{rd_count}": str(data["count"]),
            "{rd_titles}": "、".join(data["titles"]),
            "{rd_dates}": "、".join(data["dates"]),
        }
        for doc_id, data in summary_map.items()
    }
    return rows_map, result_summary


def related_rundown_items(doc_id: int) -> list[dict[str, str]]:
    return related_rundown_map([doc_id])[0].get(int(doc_id), [])


def related_rundown_summary(doc_id: int) -> dict[str, str]:
    return related_rundown_map([doc_id])[1].get(int(doc_id), {
        "{rd_count}": "0", "{rd_titles}": "", "{rd_dates}": "",
    })
