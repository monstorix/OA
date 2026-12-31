"""身份组与权限适配层：底层使用 Django `auth_group` / `auth_permission`。

对外提供面向权限与身份组的小型查询接口，视图与模板继续使用
「docs.view」这类权限键；实际存储为 Django 原生权限表：

- 权限：`auth_permission`（归属 `core/rbac` ContentType，codename 即权限键）；
- 身份组：`auth_group` + `auth_group_permissions`；
- 用户指派：`auth_user_groups`；
- 自定义组显示名：`role_profiles`（Django `Group` 没有 label 字段）。
"""

from __future__ import annotations

import contextvars

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache

from core import permissions as perms_cat
from core.models import RoleProfile

# 权限快照：每个请求内用 contextvar 复用；跨请求用 Django cache 共享，
# 通过版本号在写入时立即失效（共享缓存后端下所有 worker 同时失效；
# LocMem 等进程内后端由短 TTL 兜底）。认证表异常时退回默认快照且不写入缓存。
_SNAPSHOT = contextvars.ContextVar("oa_rbac_snapshot", default=None)
_IN_REQUEST = contextvars.ContextVar("oa_rbac_in_request", default=False)

_CACHE_VERSION_KEY = "oa:rbac:version"
_CACHE_SNAPSHOT_KEY = "oa:rbac:snapshot:%s"
_DEFAULT_CACHE_TTL = 30

PERM_CONTENT_TYPE = ("core", "rbac")


def begin_request() -> None:
    """每个请求开始时调用，清空上个请求遗留的快照。"""
    _SNAPSHOT.set(None)
    _IN_REQUEST.set(True)


def end_request() -> None:
    _SNAPSHOT.set(None)
    _IN_REQUEST.set(False)


def _snapshot_cache_ttl() -> int:
    try:
        value = int(getattr(settings, "RBAC_SNAPSHOT_CACHE_TTL", _DEFAULT_CACHE_TTL))
    except (TypeError, ValueError):
        value = _DEFAULT_CACHE_TTL
    return max(1, value)


def _cache_version() -> int:
    """共享快照版本号；缓存不可用时返回 0（退化为每次构建）。"""
    try:
        value = cache.get(_CACHE_VERSION_KEY)
        if value is None:
            cache.add(_CACHE_VERSION_KEY, 1, None)
            value = cache.get(_CACHE_VERSION_KEY)
        return int(value or 1)
    except Exception:  # noqa: BLE001 —— 缓存故障不影响权限判定
        return 0


def _bump_cache_version() -> None:
    try:
        cache.add(_CACHE_VERSION_KEY, 1, None)
        try:
            cache.incr(_CACHE_VERSION_KEY)
        except (NotImplementedError, ValueError):
            current = int(cache.get(_CACHE_VERSION_KEY) or 1)
            cache.set(_CACHE_VERSION_KEY, current + 1, None)
    except Exception:  # noqa: BLE001 —— 缓存故障时仅清当前进程快照
        pass


def bust_cache() -> None:
    """权限变更后立即失效：清当前请求快照并递增共享缓存版本。"""
    _SNAPSHOT.set(None)
    _bump_cache_version()


def _permission_content_type():
    ct, _created = ContentType.objects.get_or_create(
        app_label=PERM_CONTENT_TYPE[0], model=PERM_CONTENT_TYPE[1]
    )
    return ct


def _permission_map() -> dict[str, Permission]:
    ct = _permission_content_type()
    existing = {
        perm.codename: perm
        for perm in Permission.objects.filter(content_type=ct)
        if perm.codename in perms_cat.ALL_PERMS
    }
    for key in perms_cat.PERM_KEYS:
        if key not in perms_cat.ALL_PERMS:
            continue
        if key not in existing:
            existing[key], _created = Permission.objects.get_or_create(
                content_type=ct,
                codename=key,
                defaults={"name": perms_cat.PERM_LABELS.get(key, key)},
            )
    return existing


def _default_snapshot() -> dict:
    return {
        "groups": {
            key: {
                "label": spec["label"],
                "perms": set(spec["perms"]),
                "builtin": bool(spec.get("builtin")),
            }
            for key, spec in perms_cat.DEFAULT_GROUPS.items()
        },
        "users": {},
    }


_GROUP_ORDER = {"admin": 0, "editor": 1, "reporter": 2}


def _sort_group_keys(keys) -> tuple[str, ...]:
    """身份组展示/主组顺序：内置 admin/editor/reporter 在前，自定义组按 key。"""
    return tuple(sorted(set(keys), key=lambda key: (
        _GROUP_ORDER.get(key, len(_GROUP_ORDER)), key,
    )))


def _build_snapshot() -> dict:
    """从 Django auth 表构建组定义与用户指派快照（仅内部缓存使用）。"""
    snapshot = _default_snapshot()
    snapshot["groups"] = {}
    perm_keys = set(perms_cat.ALL_PERMS)

    profiles = {
        profile.group_id: profile.label
        for profile in RoleProfile.objects.all()
    }
    for group in Group.objects.all().order_by("name").prefetch_related("permissions"):
        perms = {
            perm.codename
            for perm in group.permissions.all()
            if perm.codename in perm_keys
        }
        default_label = perms_cat.DEFAULT_GROUPS.get(group.name, {}).get("label")
        snapshot["groups"][group.name] = {
            "label": profiles.get(group.id) or default_label or group.name,
            "perms": perms,
            "builtin": group.name in perms_cat.DEFAULT_GROUPS,
        }

    User = get_user_model()
    for user in User.objects.order_by("id").prefetch_related("groups").only("id"):
        names = [
            group.name for group in user.groups.all()
            if group.name in snapshot["groups"]
        ]
        if names:
            snapshot["users"][str(user.id)] = list(_sort_group_keys(names))
    return snapshot


def _snapshot(force: bool = False) -> dict:
    if not force:
        cached = _SNAPSHOT.get()
        if cached is not None:
            return cached

    snapshot = None
    version = 0
    if not force:
        version = _cache_version()
        if version:
            try:
                snapshot = cache.get(_CACHE_SNAPSHOT_KEY % version)
            except Exception:  # noqa: BLE001
                snapshot = None

    if snapshot is None:
        try:
            snapshot = _build_snapshot()
        except Exception:  # noqa: BLE001 —— 认证表异常时退回默认，不让整站 500
            return _default_snapshot()
        if not snapshot["groups"]:
            return _default_snapshot()
        if not force and version:
            try:
                cache.set(
                    _CACHE_SNAPSHOT_KEY % version,
                    snapshot,
                    _snapshot_cache_ttl(),
                )
            except Exception:  # noqa: BLE001
                pass

    if not force and _IN_REQUEST.get():
        _SNAPSHOT.set(snapshot)
    return snapshot


# ---------------------------------------------------------------- 查询接口
def group_list(force: bool = False) -> list[dict]:
    """全部身份组（内置 admin/editor/reporter 在前，自定义组按 key 排序）。"""
    groups = _snapshot(force)["groups"]
    keys = _sort_group_keys(groups.keys())
    return [
        {
            "key": key,
            "label": groups[key]["label"],
            "perms": frozenset(groups[key]["perms"]),
            "builtin": bool(groups[key]["builtin"]),
        }
        for key in keys
    ]


def group_spec(key: str, force: bool = False) -> dict | None:
    """按 key 取单个身份组定义；不存在返回 None。"""
    spec = _snapshot(force)["groups"].get(key)
    if spec is None:
        return None
    return {
        "key": key,
        "label": spec["label"],
        "perms": frozenset(spec["perms"]),
        "builtin": bool(spec["builtin"]),
    }


def group_exists(key: str, force: bool = False) -> bool:
    return key in _snapshot(force)["groups"]


def group_label(key: str) -> str:
    spec = _snapshot()["groups"].get(key)
    return spec["label"] if spec else key


def group_has_perm(key: str, perm: str) -> bool:
    spec = _snapshot()["groups"].get(key)
    return bool(spec and perm in spec["perms"])


def can_manage_group(user, key: str) -> bool:
    """操作者能否管理/授予该身份组：组的权限集必须是自身权限集的子集。

    用于防止拥有 `users.manage` 或 `roles.manage` 但权限受限的账号
    通过指派身份组、编辑权限组来越权提权；管理员（全权）不受影响。
    """
    spec = _snapshot()["groups"].get(key)
    if spec is None:
        return False
    return set(spec["perms"]).issubset(permissions_for(user))


def can_manage_account(actor, target) -> bool:
    """操作者能否编辑/删除目标账号：目标有效权限并集不得高于操作者。"""
    if actor is None or target is None:
        return False
    return permissions_for(target).issubset(permissions_for(actor))


def member_ids_for_groups(keys, exclude: int | None = None) -> list[int]:
    """共享任一给定身份组的用户 id 列表（从快照内存映射计算，不遍历 ORM）。"""
    wanted = set(keys or ())
    if not wanted:
        return []
    snapshot = _snapshot()
    valid_groups = snapshot["groups"]
    result: list[int] = []
    for raw_uid, raw in snapshot.get("users", {}).items():
        try:
            uid = int(raw_uid)
        except (TypeError, ValueError):
            continue
        if exclude is not None and uid == int(exclude):
            continue
        assigned = [raw] if isinstance(raw, str) else list(raw or [])
        if any(key in wanted and key in valid_groups for key in assigned):
            result.append(uid)
    return sorted(result)


def active_user_ids_with_perm(perm: str) -> set[int]:
    """当前仍启用且有效拥有某权限的用户 id 集合（用于最后权限管理员守卫）。"""
    snapshot = _snapshot()
    capable = {
        key for key, spec in snapshot["groups"].items()
        if perm in spec["perms"]
    }
    if not capable:
        return set()
    from django.contrib.auth import get_user_model

    User = get_user_model()
    group_map = snapshot["users"]
    valid_groups = snapshot["groups"]
    result: set[int] = set()
    for uid in User.objects.filter(is_active=True).values_list("id", flat=True):
        raw = group_map.get(str(uid))
        keys = [raw] if isinstance(raw, str) else list(raw or [])
        keys = [key for key in keys if key in valid_groups]
        if any(key in capable for key in keys):
            result.add(int(uid))
    return result


def assigned_group_keys(uid: int) -> tuple[str, ...]:
    """用户在 auth_user_groups 中被直接指派的所有组 key；无指派返回空元组。"""
    if not uid:
        return ()
    raw = _snapshot().get("users", {}).get(str(uid))
    if isinstance(raw, str):
        raw = [raw]
    return _sort_group_keys(raw or ())


def assigned_group_key(uid: int) -> str:
    """兼容旧接口：主指派组 key；无指派返回空串。"""
    keys = assigned_group_keys(uid)
    return keys[0] if keys else ""


def group_keys_for(user) -> tuple[str, ...]:
    """用户显式身份组 key 元组（多组；未分组返回空元组，不再隐式回退 reporter）。"""
    snapshot = _snapshot()
    uid = getattr(user, "id", None)
    if not uid:
        return ()
    raw = snapshot.get("users", {}).get(str(uid))
    if isinstance(raw, str):
        raw = [raw]
    keys = [key for key in (raw or []) if key in snapshot["groups"]]
    return _sort_group_keys(keys) if keys else ()


def group_key_for(user) -> str:
    """兼容旧接口：主身份组 key（按内置优先/名称排序取首个；未分组返回空串）。"""
    keys = group_keys_for(user)
    return keys[0] if keys else ""


def group_labels_for(user) -> tuple[str, ...]:
    snapshot = _snapshot()
    labels: list[str] = []
    for key in group_keys_for(user):
        spec = snapshot["groups"].get(key)
        label = (spec or {}).get("label") or key
        if label and label not in labels:
            labels.append(label)
    return tuple(labels)


def group_of(user) -> dict:
    snapshot = _snapshot()
    keys = group_keys_for(user)
    specs = [
        snapshot["groups"].get(key) for key in keys
        if snapshot["groups"].get(key)
    ]
    perms: set[str] = set()
    labels: list[str] = []
    for spec in specs:
        perms |= set(spec["perms"])
        label = spec["label"]
        if label and label not in labels:
            labels.append(label)
    if not labels:
        return {
            "label": "未分组",
            "perms": frozenset(),
            "builtin": False,
        }
    return {
        "label": "、".join(labels),
        "perms": frozenset(perms),
        "builtin": all(spec["builtin"] for spec in specs),
    }


def label_for(user) -> str:
    return group_of(user).get("label") or "未分组"


def permissions_for(user) -> frozenset[str]:
    if not getattr(user, "is_authenticated", False):
        return frozenset()
    return frozenset(group_of(user).get("perms") or ())


def has_perm(user, perm: str, obj=None) -> bool:
    """是否具备某权限；传 obj 时对齐 Django 的对象级判定。"""
    if obj is not None:
        return _object_perm(user, perm, obj)
    return perm in permissions_for(user)


def _object_perm(user, perm: str, obj) -> bool:
    if perm in ("docs.edit.own", "docs.edit.any"):
        from core import scope

        return scope.can_edit(user, obj)
    return has_perm(user, perm)


def can(user, perm: str, obj=None) -> bool:
    """模板里用的名字（`{% if can('docs.delete') %}`）。"""
    return has_perm(user, perm, obj)


# ---------------------------------------------------------------- 写入（管理页）
def save_group(key: str, label: str, perms) -> None:
    key = (key or "").strip()
    if not key:
        return
    group, _created = Group.objects.update_or_create(name=key)
    RoleProfile.objects.update_or_create(
        group=group, defaults={"label": (label or key)[:60]}
    )
    wanted = {str(perm).strip() for perm in perms if str(perm).strip()}
    # 串联单「编排」包含查看/打印/导出：保存时自动补齐 rundown.use，避免写含读缺失。
    if "rundown.edit" in wanted:
        wanted.add("rundown.use")
    permission_map = _permission_map()
    group.permissions.set([
        permission_map[perm] for perm in wanted if perm in permission_map
    ])
    bust_cache()


def delete_group(key: str) -> None:
    if key in perms_cat.DEFAULT_GROUPS:
        return  # 内置组不允许删除，只能改权限
    from core.models import ReviewStage

    stage = ReviewStage.objects.filter(groups__name=key).first()
    if stage is not None:
        raise ValueError(
            "该身份组已被审核流程阶段「%s」绑定，请先解除绑定" % stage.name
        )
    Group.objects.filter(name=key).delete()
    bust_cache()


def set_user_groups(uid: int, groups) -> None:
    """设置用户的多个身份组（传空集合则清空，按无分组策略回退）。"""
    User = get_user_model()
    user = User.objects.filter(pk=uid).first()
    if user is None:
        return
    keys: list[str] = []
    for raw in groups or ():
        key = str(raw or "").strip()
        if key and key not in keys:
            keys.append(key)
    if not keys:
        user.groups.clear()
    else:
        user.groups.set(list(Group.objects.filter(name__in=keys)))
    bust_cache()


def set_user_group(uid: int, group: str) -> None:
    """兼容旧接口：设置单个身份组（传空串清空）。"""
    key = (group or "").strip()
    set_user_groups(uid, [key] if key else [])
