"""稿件列表/检索共用的小工具（标签徽章、合作记者、日期与状态归一）。"""

from __future__ import annotations

from datetime import datetime

from core.models import Doc, DocReporter, DocTag, OAUser, Tag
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
    links = list(
        DocTag.objects.filter(doc_id__in=doc_ids)
        .order_by("doc_id", "tags_id")
        .values_list("doc_id", "tags_id")
    )
    tag_ids = {int(tag_id) for _, tag_id in links}
    tags = {tag.id: tag for tag in Tag.objects.filter(id__in=tag_ids)}
    result: dict[int, list[dict]] = {}
    for doc_id, tag_id in links:
        tag = tags.get(int(tag_id))
        if tag is None:
            continue
        result.setdefault(int(doc_id), []).append(
            {
                "id": int(tag_id),
                "name": tag.name or "",
                "color": tag_color(tag.color),
                "kind": 2 if int(tag.kind or 3) == 2 else 3,
            }
        )
    return result


def collaborator_map(doc_ids: list[int]) -> dict[int, dict]:
    if not doc_ids:
        return {}
    main_ids = dict(
        Doc.objects.filter(id__in=doc_ids).values_list("id", "Reporter")
    )
    links = list(
        DocReporter.objects.filter(doc_id__in=doc_ids)
        .order_by("doc_id", "user_id")
        .values_list("doc_id", "user_id")
    )
    users = {
        user.id: user.username or ""
        for user in OAUser.objects.filter(
            id__in={int(uid) for _, uid in links}
        )
    }
    result: dict[int, dict] = {}
    for doc_id, user_id in links:
        if int(user_id) == int(main_ids.get(int(doc_id)) or 0):
            continue
        item = result.setdefault(int(doc_id), {"count": 0, "names": []})
        item["count"] += 1
        item["names"].append(users.get(int(user_id), "（已删除用户）"))
    return result
