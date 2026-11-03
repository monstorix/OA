"""身份组与权限解析：配置存在 `site_settings` 键值表里，不新增表、不改旧库结构。

存储布局（每行值都远小于 255 字符上限）：

| 键 | 值 | 说明 |
| --- | --- | --- |
| `rbac_group_<key>` | `<中文名>|<36进制掩码>` | 身份组与它的权限集 |
| `rbac_urole_<中文角色>` | 组 key | 旧库 `oauser.urole` → 身份组 |
| `rbac_user_<uid>` | 组 key | 单用户直接指派（优先于 urole 映射） |

解析顺序：**用户直接指派 → urole 映射 → 内置默认（reporter）**。
默认组（admin/editor/reporter）始终存在，权限可在页面上改；自定义组可增删。
"""

from __future__ import annotations

import time

from core import permissions as perms_cat
from core.models import SiteSetting

GROUP_PREFIX = "rbac_group_"
UROLE_PREFIX = "rbac_urole_"
USER_PREFIX = "rbac_user_"
CACHE_TTL = 10.0

_cache: dict = {"at": 0.0, "data": None}


def bust_cache() -> None:
    _cache["at"] = 0.0
    _cache["data"] = None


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
        "urole": dict(perms_cat.DEFAULT_UROLE_MAP),
        "users": {},
    }


def load_config(force: bool = False) -> dict:
    now = time.time()
    if not force and _cache["data"] is not None and now - _cache["at"] < CACHE_TTL:
        return _cache["data"]

    config = _default_config()
    try:
        rows = SiteSetting.objects.filter(
            setting_key__startswith="rbac_"
        ).values_list("setting_key", "setting_value")
    except Exception:  # noqa: BLE001 —— 设置表异常时退回默认，不让整站 500
        rows = []

    for key, value in rows:
        value = value or ""
        if key.startswith(GROUP_PREFIX):
            group_key = key[len(GROUP_PREFIX):]
            label, _, mask = value.partition("|")
            config["groups"][group_key] = {
                "label": label or group_key,
                "perms": perms_cat.decode_mask(mask),
                "builtin": group_key in perms_cat.DEFAULT_GROUPS,
            }
        elif key.startswith(UROLE_PREFIX):
            config["urole"][key[len(UROLE_PREFIX):]] = value.strip()
        elif key.startswith(USER_PREFIX):
            uid = key[len(USER_PREFIX):]
            if value.strip():
                config["users"][uid] = value.strip()

    _cache["at"] = now
    _cache["data"] = config
    return config


def group_key_for(user) -> str:
    """用户 → 身份组 key（用户指派优先，其次旧中文角色映射）。"""
    config = load_config()
    uid = getattr(user, "id", None)
    if uid and str(uid) in config["users"]:
        return config["users"][str(uid)]
    urole = (getattr(user, "urole", "") or "").strip()
    group = config["urole"].get(urole, "reporter")
    return group if group in config["groups"] else "reporter"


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


def has_perm(user, perm: str) -> bool:
    return perm in permissions_for(user)


def can(user, perm: str) -> bool:
    """模板里用的名字（`{% if can('docs.delete') %}`）。"""
    return has_perm(user, perm)


# ---------------------------------------------------------------- 写入（管理页）
def save_group(key: str, label: str, perms) -> None:
    key = (key or "").strip()
    if not key:
        return
    value = "%s|%s" % ((label or key)[:60], perms_cat.encode_mask(perms))
    SiteSetting.objects.update_or_create(
        setting_key=GROUP_PREFIX + key[:36],
        defaults={"setting_value": value[:255]},
    )
    bust_cache()


def delete_group(key: str) -> None:
    if key in perms_cat.DEFAULT_GROUPS:
        return  # 内置组不允许删除，只能改权限
    SiteSetting.objects.filter(setting_key=GROUP_PREFIX + key).delete()
    SiteSetting.objects.filter(setting_value=key).filter(
        setting_key__startswith=UROLE_PREFIX
    ).delete()
    SiteSetting.objects.filter(setting_value=key).filter(
        setting_key__startswith=USER_PREFIX
    ).delete()
    bust_cache()


def set_urole_group(urole: str, group: str) -> None:
    urole = (urole or "").strip()
    if not urole:
        return
    SiteSetting.objects.update_or_create(
        setting_key=UROLE_PREFIX + urole[:36],
        defaults={"setting_value": (group or "reporter")[:36]},
    )
    bust_cache()


def set_user_group(uid: int, group: str) -> None:
    key = USER_PREFIX + str(int(uid))
    if not group:
        SiteSetting.objects.filter(setting_key=key).delete()
    else:
        SiteSetting.objects.update_or_create(
            setting_key=key, defaults={"setting_value": group[:36]}
        )
    bust_cache()
