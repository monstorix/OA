"""稿件列表/检索共用的小工具（标签徽章、合作记者、日期与状态归一）。"""

from __future__ import annotations

from datetime import datetime

from django.db import connection

from core.tagconfig import tag_color


def fmt_datetime(value: datetime | None) -> str:
    return value.strftime("%Y/%m/%d %H:%M") if value else ""


def fmt_play_date(value: datetime | None) -> str:
    if not value:
        return ""
    if value.hour == 0 and value.minute == 0 and value.second == 0:
        return value.strftime("%Y-%m-%d")
    return value.strftime("%Y-%m-%d %H:%M:%S")


def status_of(value) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        number = 0
    return number if number in (0, 1, 2) else 0


def doc_type_of(value) -> int:
    try:
        return 1 if int(str(value).strip()) == 1 else 0
    except (TypeError, ValueError):
        return 0


def tag_map(doc_ids: list[int]) -> dict[int, list[dict]]:
    if not doc_ids:
        return {}
    placeholder = ",".join(["%s"] * len(doc_ids))
    with connection.cursor() as cur:
        cur.execute(
            "SELECT dt.doc_id, t.id, t.name, t.color, t.kind "
            "FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id "
            f"WHERE dt.doc_id IN ({placeholder}) ORDER BY dt.doc_id, t.id",
            doc_ids,
        )
        rows = cur.fetchall()
    result: dict[int, list[dict]] = {}
    for doc_id, tag_id, name, color, kind in rows:
        result.setdefault(int(doc_id), []).append(
            {
                "id": int(tag_id),
                "name": name or "",
                "color": tag_color(color),
                "kind": 2 if int(kind or 3) == 2 else 3,
            }
        )
    return result


def collaborator_map(doc_ids: list[int]) -> dict[int, dict]:
    if not doc_ids:
        return {}
    placeholder = ",".join(["%s"] * len(doc_ids))
    with connection.cursor() as cur:
        cur.execute(
            "SELECT dr.doc_id, u.username FROM doc_reporters dr "
            "INNER JOIN oauser u ON u.id = dr.user_id "
            "INNER JOIN doc d ON d.id = dr.doc_id "
            f"WHERE dr.doc_id IN ({placeholder}) AND dr.user_id <> d.Reporter "
            "ORDER BY dr.doc_id, dr.user_id",
            doc_ids,
        )
        rows = cur.fetchall()
    result: dict[int, dict] = {}
    for doc_id, name in rows:
        item = result.setdefault(int(doc_id), {"count": 0, "names": []})
        item["count"] += 1
        item["names"].append(name or "")
    return result
