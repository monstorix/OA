"""稿件列表/检索共用的小工具（标签徽章、合作记者、日期与状态归一）。"""

from __future__ import annotations

from datetime import datetime

from django.db.models import Q
from core.models import Doc, DocEditLock, DocReporter, DocRevision, DocTag, OAUser, Tag
from core.tagconfig import tag_color


def fmt_datetime(value: datetime | None) -> str:
    return value.strftime("%Y/%m/%d %H:%M") if value else ""


def fmt_play_date(value: datetime | None) -> str:
    if not value:
        return ""
    if value.hour == 0 and value.minute == 0 and value.second == 0:
        return value.strftime("%Y-%m-%d")
    return value.strftime("%Y-%m-%d %H:%M:%S")


def short_datetime(text: str) -> str:
    """把 `2026-09-24 20:00:00` / `2026-09-24` 压成 `09-24 20:00` / `09-24`。

    列表里时间只起“扫一眼”的作用，完整值放 `title` 悬停看；这样一列能同时放下
    播出与提交，不用把两列都藏起来。
    """
    text = (text or "").strip()
    if len(text) < 10:
        return text
    day = text[5:10]
    clock = text[11:16] if len(text) >= 16 else ""
    return (day + " " + clock).strip()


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


def collaborator_map(doc_ids: list[int], main_map: dict | None = None) -> dict[int, dict]:
    """合作记者映射。main_map 可由调用方传入（列表行已带 Reporter），省一次查询。"""
    if not doc_ids:
        return {}
    main_ids = main_map if main_map is not None else dict(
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


def archive_include_enabled() -> bool:
    """站点开关：是否把冷备池纳入查询（site_settings.archive_include=1）。"""
    from core.models import SiteSetting

    return SiteSetting.objects.filter(
        setting_key="archive_include", setting_value="1"
    ).exists()


def pool_q(include_archived: bool = False) -> Q:
    """展示性查询的范围过滤（唯一入口）：排除回收站，默认排除冷备池。

    - 回收站：deleted_at 非空（软删除）；
    - 冷备池：pool=1（管理员按记者活跃/时间范围批量归档），默认不参与查询；
    - include_archived=True 时的语义是「管理员显式要求把冷备区纳入本次查询」。

    只应用于**展示性列表/检索**；编辑、保存、详情直达不受影响（归档稿仍可
    通过直达链接打开）。
    """
    condition = Q(deleted_at__isnull=True)
    if include_archived:
        return condition & Q(pool__in=(0, 1))
    return condition & Q(pool=0)


def soft_delete(doc_id: int, user_id: int) -> None:
    """软删除：进回收站（30 天惰性彻底删除）。"""
    Doc.objects.filter(id=doc_id).update(deleted_at=datetime.now(), deleted_by=user_id)


def restore(doc_id: int) -> None:
    """从回收站恢复。"""
    Doc.objects.filter(id=doc_id).update(deleted_at=None, deleted_by=None)


def hard_delete(doc_id: int) -> None:
    """彻底删除：清理全部子表。

    doc_revisions / doc_edit_locks / doc_reporters / doc_tags 均无外键约束，
    必须显式删，否则扫尾会留下孤儿行（编号不复用后不会再“串”到新稿，
    但孤儿行仍会污染按 doc_id 的统计与修订面板）。
    """
    from django.db import transaction

    with transaction.atomic():
        DocTag.objects.filter(doc_id=doc_id).delete()
        DocReporter.objects.filter(doc_id=doc_id).delete()
        DocRevision.objects.filter(doc_id=doc_id).delete()
        DocEditLock.objects.filter(doc_id=doc_id).delete()
        Doc.objects.filter(pk=doc_id).delete()


def recycle_purge_expired(days: int = 30) -> int:
    """惰性清理：彻底删除软删超过 N 天的稿件（进回收站页时顺带执行）。"""
    from datetime import timedelta

    cutoff = datetime.now() - timedelta(days=days)
    ids = list(Doc.objects.filter(deleted_at__lt=cutoff).values_list("id", flat=True))
    for doc_id in ids:
        hard_delete(doc_id)
    return len(ids)


def next_doc_id() -> int:
    """doc 表的下一个编号：``MAX(id)+1`` 与 ``AUTO_INCREMENT`` 取大值——只增不退。

    旧站 `idalloc.asp` 是「最小空洞优先」的分配器（还带引用守卫）；新栈改成纯追加，
    原因：稿件编号是对外可见的——打印稿、外部链接、串联动单条目
    （`rundown_item.doc_id`）、迁移对账表（`doc_old_map.doc_id`）都按它引用。
    一旦回收站彻底删除造成空洞又被新稿填上，旧编号就会指向另一篇内容，
    这类错位事后极难发现。代价只是编号不连续，完全可接受。

    为什么还要看 AUTO_INCREMENT：只算 MAX+1 时，如果“最大的那几篇”被彻底删除，
    MAX 会回退，新稿就会复用刚刚删掉的尾号；AUTO_INCREMENT 对 DELETE 不会回退，
    两者取大才能保证编号单调。
    """
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM doc")
        max_next = int(cur.fetchone()[0] or 1)
        cur.execute(
            "SELECT AUTO_INCREMENT FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_name = 'doc'"
        )
        row = cur.fetchone()
    auto_next = int(row[0]) if row and row[0] else 1
    return max(max_next, auto_next)


def next_free_id() -> int:
    """（已废弃）旧名，等价于 ``next_doc_id()``；保留仅为兼容外部脚本。"""
    return next_doc_id()
