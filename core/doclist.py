"""稿件列表/检索共用的小工具（标签徽章、合作记者、日期与状态归一）。"""

from __future__ import annotations

from datetime import datetime

from django.db.models import Count, Max, Q
from core.models import (
    Doc, DocEditLock, DocEditTabLock, DocReporter, DocRevision, DocTag, OAUser, Tag,
)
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


def tag_map(doc_ids: list[int]) -> dict[int, list[dict]]:
    if not doc_ids:
        return {}
    links = list(
        DocTag.objects.filter(doc_id__in=doc_ids)
        .order_by("doc_id", "tag_id")
        .values_list("doc_id", "tag_id")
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
    """合作记者映射。main_map 可由调用方传入（列表行已带 reporter_id），省一次查询。"""
    if not doc_ids:
        return {}
    main_ids = main_map if main_map is not None else dict(
        Doc.objects.filter(id__in=doc_ids).values_list("id", "reporter_id")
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


POOL_ACTION_LABELS = {
    "archive": "移入冷备",
    "restore": "移回热区",
    "include": "查询开关",
}


def log_pool_op(user, action: str, *, mode: str = "", cond_text: str = "",
                doc_count: int = 0, reporter_ids=(), date_from=None,
                date_to=None) -> None:
    """写一笔存储池操作台账（调用方应在同一事务内，与改动一起提交）。

    `reporter_ids` 只对「按记者」口径有意义；日期口径记 `date_from/date_to`。
    用户名为快照，账号改名/停用后仍读得懂。
    """
    from core import syslog
    from core.models import DocPoolLog

    created_at = datetime.now()
    count = max(0, int(doc_count))
    reporter_list = []
    for item in reporter_ids:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value > 0:
            reporter_list.append(value)
    DocPoolLog.objects.create(
        created_at=created_at,
        user_id=getattr(user, "id", None) or None,
        user_name=(getattr(user, "username", "") or "")[:64],
        action=action[:16],
        mode=(mode or "")[:16],
        cond_text=(cond_text or "")[:255],
        doc_count=count,
        reporter_ids=",".join(str(i) for i in reporter_ids if i)[:255],
        date_from=date_from,
        date_to=date_to,
    )
    if action == "include":
        summary = (cond_text or "").strip() or "调整查询开关"
    else:
        label = {"archive": "移入冷备", "restore": "移回热区"}.get(action, action)
        cond = (cond_text or "").strip()
        summary = ("%s %d 篇：%s" % (label, count, cond)).rstrip("：")
    syslog.log_event(
        actor=user,
        category="pool",
        action="pool.%s" % action[:16],
        summary=summary,
        target_type="pool",
        target_label=cond_text or "",
        detail={
            "mode": mode or "",
            "doc_count": count,
            "reporter_ids": reporter_list,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
            "cond_text": cond_text or "",
        },
        created_at=created_at,
    )


def pool_stats_by_reporter() -> dict:
    """每位记者的热区/冷备篇数与最近投稿（一次分组查询，供存储池总览表）。

    返回 `{reporter_id: {"hot": n, "cold": n, "last_at": ..., "last_submit": ...}}`；
    热区/冷备只统计未删除稿件，最近投稿时间沿用全表口径。
    """
    stats: dict[int, dict] = {}
    rows = (
        Doc.objects.values("reporter_id")
        .annotate(
            hot=Count("id", filter=Q(deleted_at__isnull=True) & ~Q(pool=1)),
            cold=Count("id", filter=Q(deleted_at__isnull=True) & Q(pool=1)),
            last_at=Max("pool_at", filter=Q(deleted_at__isnull=True) & Q(pool=1)),
            last_submit=Max("submitted_at"),
        )
    )
    for row in rows:
        stats[int(row["reporter_id"] or 0)] = {
            "hot": int(row["hot"] or 0),
            "cold": int(row["cold"] or 0),
            "last_at": row["last_at"],
            "last_submit": row["last_submit"],
        }
    return stats


def recent_pool_logs(limit: int = 20) -> list:
    """最近的操作台账（新的在前），附动作中文名与记者名。"""
    from core.models import DocPoolLog

    logs = list(DocPoolLog.objects.order_by("-id")[:limit])
    ids = set()
    for log in logs:
        for part in (log.reporter_ids or "").split(","):
            if part.strip().isdigit():
                ids.add(int(part))
    names = dict(OAUser.objects.filter(id__in=ids).values_list("id", "username"))
    mode_labels = {"reporter": "按记者", "date": "按日期", "site": "站点开关"}
    for log in logs:
        log.action_label = POOL_ACTION_LABELS.get(log.action, log.action)
        log.mode_label = mode_labels.get(log.mode, log.mode or "—")
        log.reporter_names = "、".join(
            names.get(int(p), "#%s" % p)
            for p in (log.reporter_ids or "").split(",")
            if p.strip().isdigit()
        )
        # 「复用条件」链接：把该次操作的口径填回筛选表单，便于复核或反向执行。
        # 批次可能很大，存条件而不是 id 列表正是为了这里能一键回放。
        parts = []
        if log.mode == "reporter" and log.reporter_ids:
            parts.append("mode=reporter")
            parts += ["reporters=%s" % p.strip()
                      for p in log.reporter_ids.split(",") if p.strip().isdigit()]
        elif log.mode == "date":
            parts.append("mode=date")
            if log.date_from:
                parts.append("from=%s" % log.date_from.isoformat())
            if log.date_to:
                parts.append("to=%s" % log.date_to.isoformat())
        log.reuse_qs = "&".join(parts)
    return logs


def soft_delete(doc_id: int, user_id: int) -> None:
    """软删除：进回收站（30 天惰性彻底删除）。"""
    Doc.objects.filter(id=doc_id).update(deleted_at=datetime.now(), deleted_by_id=user_id)


def restore(doc_id: int) -> None:
    """从回收站恢复。"""
    Doc.objects.filter(id=doc_id).update(deleted_at=None, deleted_by_id=None)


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
        DocEditTabLock.objects.filter(doc_id=doc_id).delete()
        Doc.objects.filter(pk=doc_id).delete()


def recycle_purge_expired(days: int = 30) -> int:
    """彻底删除软删超过 N 天的稿件（由管理命令 purge_recycle 定时执行）。"""
    from datetime import timedelta

    cutoff = datetime.now() - timedelta(days=days)
    ids = list(Doc.objects.filter(deleted_at__lt=cutoff).values_list("id", flat=True))
    for doc_id in ids:
        hard_delete(doc_id)
    return len(ids)


# PG 取号锁：保证「同步 identity 到 MAX(id)+1」与「nextval」不会被并发拆开。
# 用事务级 advisory lock，锁随当前事务结束释放；调用方通常在保存稿件的短事务里。
_PG_DOC_ID_LOCK = 20261105


def next_doc_id() -> int:
    """doc 表的下一个编号：``MAX(id)+1`` 与自增序列取大——只增不退。

    旧站 `idalloc.asp` 是「最小空洞优先」的分配器（还带引用守卫）；新栈改成纯追加，
    原因：稿件编号是对外可见的——打印稿、外部链接、串联动单条目
    （`rundown_item.doc_id`）、迁移对账表（`doc_old_map.doc_id`）都按它引用。
    一旦回收站彻底删除造成空洞又被新稿填上，旧编号就会指向另一篇内容，
    这类错位事后极难发现。代价只是编号不连续，完全可接受。

    为什么还要看 identity 序列：只算 MAX+1 时，如果“最大的那几篇”被彻底删除，
    MAX 会回退，新稿就会复用刚刚删掉的尾号；identity 序列对 DELETE 不会回退，
    两者取大才能保证编号单调。

    PostgreSQL 注意：写路径是按 ``next_doc_id()`` 拿号后**显式 INSERT id**。
    PG 的 identity 不会因显式插入而前进，于是序列停在旧位置；之后任何不带 id
    的 ORM 插入（测试/脚本）都会撞上已被显式写过的编号（生产曾报 doc_pkey 19958
    重复）。因此这里**原子取号**：序列落后时先 setval 到 MAX+1，再 nextval。

    注意：这个函数会**消耗**一个编号，只应在“马上要插入”时调用；
    不要拿它做只读预览，否则会留下无意义的空洞。
    """
    from django.db import connection, transaction

    # 用事务级 advisory lock 包住「读序列 → 必要时 setval → nextval」，
    # 避免并发取号在两个语句之间把序列又调回去。Django 默认 autocommit 下，
    # xact lock 会随单条语句立即释放，所以这里显式开一个短事务。
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", [_PG_DOC_ID_LOCK])
            cur.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM doc")
            max_next = int(cur.fetchone()[0] or 1)

            # PG identity 序列：last_value + 1；is_called=false 表示尚未取号，
            # 下一个就是 last_value 本身（空表会 setval(..., 1, false)）。
            cur.execute("SELECT pg_get_serial_sequence('doc', 'id')")
            seq = cur.fetchone()[0]
            if not seq:
                return max_next

            cur.execute("SELECT last_value, is_called FROM " + seq)
            last, called = cur.fetchone()
            auto_next = int(last or 1) + (1 if called else 0)
            target = max(max_next, auto_next)
            if target != auto_next:
                # setval(..., false) 后 nextval 正好返回 target；
                # 不能只 setval 不取号，否则显式插入后序列仍停在 target。
                cur.execute("SELECT setval(%s, %s, false)", [seq, target])
            cur.execute("SELECT nextval(%s)", [seq])
            return int(cur.fetchone()[0])
