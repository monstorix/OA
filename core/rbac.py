"""身份组与权限适配层：底层使用 Django `auth_group` / `auth_permission`。

历史接口（`load_config` / `has_perm` / `save_group` / `set_user_group`）保持不变，
便于现有视图与模板继续使用「docs.view」这类权限键；实际存储已经迁入 Django
原生权限表：

- 权限：`auth_permission`（归属 `core/rbac` ContentType，codename 即权限键）；
- 身份组：`auth_group` + `auth_group_permissions`；
- 用户指派：`auth_user_groups`；
- 自定义组显示名：`role_profiles`（Django `Group` 没有 label 字段）。
"""

from __future__ import annotations

import time

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType

from core import permissions as perms_cat
from core.models import RoleProfile

# 权限配置缓存：每次请求都要读一次，10s 太短——远程数据库下几乎每页都要重查。
# 改动权限时本进程会 bust_cache；多进程部署下其它 worker 最迟 60s 生效，可接受。
CACHE_TTL = 60.0

_cache: dict = {"at": 0.0, "data": None}

PERM_CONTENT_TYPE = ("core", "rbac")


def bust_cache() -> None:
    _cache["at"] = 0.0
    _cache["data"] = None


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
        if key not in existing:
            existing[key], _created = Permission.objects.get_or_create(
                content_type=ct,
                codename=key,
                defaults={"name": perms_cat.PERM_LABELS.get(key, key)},
            )
    return existing


def _default_config() -> dict:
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


def _build_config() -> dict:
    """从 Django auth 表构建与旧接口同形的配置字典。"""
    config = _default_config()
    config["groups"] = {}
    perm_keys = set(perms_cat.PERM_KEYS)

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
        config["groups"][group.name] = {
            "label": profiles.get(group.id) or default_label or group.name,
            "perms": perms,
            "builtin": group.name in perms_cat.DEFAULT_GROUPS,
        }

    User = get_user_model()
    for user in User.objects.order_by("id").prefetch_related("groups").only("id"):
        groups = list(user.groups.all())
        if groups:
            config["users"][str(user.id)] = groups[0].name
    return config


def load_config(force: bool = False) -> dict:
    now = time.time()
    if not force and _cache["data"] is not None and now - _cache["at"] < CACHE_TTL:
        return _cache["data"]

    try:
        config = _build_config()
        if not config["groups"]:
            config = _default_config()
    except Exception:  # noqa: BLE001 —— 认证表异常时退回默认，不让整站 500
        config = _default_config()

    _cache["at"] = now
    _cache["data"] = config
    return config


def group_key_for(user) -> str:
    """用户 → 身份组 key（无指派时回退内置 reporter）。"""
    config = load_config()
    uid = getattr(user, "id", None)
    key = config["users"].get(str(uid), "reporter") if uid else "reporter"
    return key if key in config["groups"] else "reporter"


def group_of(user) -> dict:
    config = load_config()
    key = group_key_for(user)
    return config["groups"].get(key) or config["groups"]["reporter"]


def label_for(user) -> str:
    return group_of(user).get("label") or "记者"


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
    permission_map = _permission_map()
    group.permissions.set([
        permission_map[perm] for perm in perms if perm in permission_map
    ])
    bust_cache()


def delete_group(key: str) -> None:
    if key in perms_cat.DEFAULT_GROUPS:
        return  # 内置组不允许删除，只能改权限
    Group.objects.filter(name=key).delete()
    bust_cache()


def set_user_group(uid: int, group: str) -> None:
    User = get_user_model()
    user = User.objects.filter(pk=uid).first()
    if user is None:
        return
    if not (group or "").strip():
        user.groups.clear()
    else:
        target = Group.objects.filter(name=group.strip()).first()
        if target is None:
            user.groups.clear()
        else:
            user.groups.set([target])
    bust_cache()
