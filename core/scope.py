"""检索/预览的可见范围（唯一判定入口）。

三层范围，由身份组权限决定（权限页可勾选）：

    own   仅本人参与/上稿的稿件（默认）
    group 本人 + 同身份组同事的稿件
    all   全部稿件

权限键在 `permissions.py` 末尾追加，不改变既有位掩码下标；
判定优先级 all > group > own，因此「同时勾选」不会产生歧义。
"""

from __future__ import annotations

from django.db.models import Q

from core import rbac
from core.models import DocReporter, OAUser

SCOPE_OWN = "own"
SCOPE_GROUP = "group"
SCOPE_ALL = "all"

_TITLES = {
    SCOPE_OWN: "仅本人参与的稿件",
    SCOPE_GROUP: "本人与本组同事的稿件",
    SCOPE_ALL: "全部稿件",
}
_LIST_LABELS = {
    SCOPE_OWN: "我的稿件",
    SCOPE_GROUP: "本组稿件",
    SCOPE_ALL: "全部稿件",
}


def scope_of(user) -> str:
    """当前用户的检索/可阅读范围。"""
    if rbac.has_perm(user, "search.scope.all"):
        return SCOPE_ALL
    if rbac.has_perm(user, "search.scope.group"):
        return SCOPE_GROUP
    return SCOPE_OWN


def title_of(scope: str) -> str:
    return _TITLES.get(scope, _TITLES[SCOPE_OWN])


def list_scope_label(scope: str) -> str:
    return _LIST_LABELS.get(scope, _LIST_LABELS[SCOPE_OWN])


def list_scope_choices(user) -> list[dict]:
    """稿件库范围筛选可选项：不得超过账号的可阅读范围（own ⊂ group ⊂ all）。"""
    readable = scope_of(user)
    if readable == SCOPE_ALL:
        keys = (SCOPE_OWN, SCOPE_GROUP, SCOPE_ALL)
    elif readable == SCOPE_GROUP:
        keys = (SCOPE_OWN, SCOPE_GROUP)
    else:
        keys = (SCOPE_OWN,)
    return [{"key": key, "label": list_scope_label(key)} for key in keys]


def default_list_scope(user) -> str:
    """稿件库默认显示范围。

    - 有 `docs.edit.any` 的编辑/管理员：默认沿用可阅读范围（通常是全部）；
    - 其他账号（记者等）：即使被授予可阅读他稿，列表默认仍只显示本人稿件，
      需要时用列表范围筛选器切换到本组/全部可读稿件。
    """
    readable = scope_of(user)
    if rbac.has_perm(user, "docs.edit.any"):
        return readable
    return SCOPE_OWN


def resolve_list_scope(user, raw) -> str:
    raw = (raw or "").strip().lower()
    allowed = {item["key"] for item in list_scope_choices(user)}
    if raw in allowed:
        return raw
    default = default_list_scope(user)
    return default if default in allowed else SCOPE_OWN


def _group_member_ids(user) -> list[int]:
    """与本人共享任一身份组的同事 id（不包含自己）。用户量级小，直接遍历判定。"""
    keys = set(rbac.group_keys_for(user))
    if not keys:
        return []
    ids = []
    for item in OAUser.objects.all().only("id", "username"):
        if item.id == getattr(user, "id", None):
            continue
        if keys & set(rbac.group_keys_for(item)):
            ids.append(item.id)
    return ids


def own_q(user) -> Q:
    """本人参与（主记者或合作记者）的稿件。

    注意：合作稿的匹配**必须用字面量 id 列表**而不是 `id__in=子查询`——
    MySQL/MariaDB 对 `OR col IN (子查询)` 会改写成 DEPENDENT SUBQUERY（每行执行
    一次子查询）；生产库在远端时每次子查询就是一次网络往返，2 万行的列表页
    实测 86 秒（本机 RTT≈0 只有 15ms，掩盖了问题）。字面量 IN 列表走索引，
    且本人参与的稿件通常只有几十篇，列表很小。
    """
    coop_ids = list(
        DocReporter.objects.filter(user_id=user.id).values_list("doc_id", flat=True)
    )
    return Q(reporter_id=user.id) | Q(id__in=coop_ids)


def filter_q_for_scope(user, scope: str) -> Q:
    """按指定范围构造 filter() 条件（供可读范围与稿件库列表范围共用）。"""
    if scope == SCOPE_ALL:
        return Q()
    condition = own_q(user)
    if scope == SCOPE_GROUP:
        members = _group_member_ids(user)
        if members:
            return condition | Q(reporter_id__in=members)
    return condition


def filter_q(user) -> Q:
    """可直接用于 filter() 的可阅读范围条件（all 时为空 Q）。"""
    return filter_q_for_scope(user, scope_of(user))


def list_filter_q(user, list_scope: str) -> Q:
    """稿件库列表范围条件。

    列表范围必须是可阅读范围的子集（`resolve_list_scope` 已校验），因此不会越权；
    默认只看本人稿件也不会影响检索、扩展接口等按可阅读范围取数。
    """
    allowed = {item["key"] for item in list_scope_choices(user)}
    effective = list_scope if list_scope in allowed else default_list_scope(user)
    if effective not in allowed:
        effective = SCOPE_OWN
    return filter_q_for_scope(user, effective)


def can_see(user, doc) -> bool:
    """单篇可见性（预览用）：与列表口径保持一致。"""
    scope = scope_of(user)
    if scope == SCOPE_ALL:
        return True
    if getattr(doc, "reporter_id", None) == getattr(user, "id", None):
        return True
    if DocReporter.objects.filter(doc_id=doc.id, user_id=user.id).exists():
        return True
    if scope == SCOPE_GROUP:
        return doc.reporter_id in set(_group_member_ids(user))
    return False


def can_read(user, doc) -> bool:
    """能否进入只读查看（只读编辑页/记录页）。

    - 可编辑本稿件（docs.edit.own/any）→ 可编辑页与记录页都可读；
    - 否则需具备 `docs.view` 或 `search.use` 之一，且稿件在当前可见范围内。
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if doc is None:
        return False
    if can_edit(user, doc):
        return True
    if not (rbac.has_perm(user, "docs.view") or rbac.has_perm(user, "search.use")):
        return False
    return can_see(user, doc)


def can_edit(user, doc) -> bool:
    """能否改这份稿件（唯一判定，列表按钮与保存校验共用）。

    有 `docs.edit.any` → 全部；否则需 `docs.edit.own` 且是主记者或合作记者。
    """
    if rbac.has_perm(user, "docs.edit.any"):
        return True
    if not doc:
        return True
    if not rbac.has_perm(user, "docs.edit.own"):
        return False
    if doc.reporter_id == getattr(user, "id", None):
        return True
    return DocReporter.objects.filter(doc_id=doc.id, user_id=user.id).exists()


def note(user) -> str:
    """页面上的一句话提示；全量范围时无需提示。"""
    scope = scope_of(user)
    if scope == SCOPE_ALL:
        return ""
    tail = "如需扩大范围，请联系管理员在「权限设置」中调整。"
    return "当前可见范围：%s（检索、稿件库与计分均受此范围限制）。%s" % (title_of(scope), tail)


def short_note(user) -> str:
    """页头用的短提示；全量范围时为空，避免占一整条提示条。"""
    scope = scope_of(user)
    return "" if scope == SCOPE_ALL else title_of(scope)
