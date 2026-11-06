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

from django.db import connection

from core import permissions as perms_cat
from core.models import SiteSetting

GROUP_PREFIX = "rbac_group_"
UROLE_PREFIX = "rbac_urole_"
USER_PREFIX = "rbac_user_"
# 权限配置缓存：每次请求都要读一次，10s 太短——远程数据库下几乎每页都要重查。
# 改动权限时本进程会 bust_cache；多进程部署下其它 worker 最迟 60s 生效，可接受。
CACHE_TTL = 60.0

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


VERSION_KEY = "rbac_version"


def _apply_upgrades(config: dict, stored_version: int) -> bool:
    """把旧配置补到当前目录版本。返回是否有改动（需要落库）。"""
    changed = False
    for version in range(stored_version + 1, perms_cat.CATALOG_VERSION + 1):
        grants = perms_cat.UPGRADE_GRANTS.get(version) or {}
        for group_key, extra in grants.items():
            spec = config["groups"].get(group_key)
            if spec is None:
                continue
            missing = set(extra) - spec["perms"]
            if missing:
                spec["perms"] |= missing
                changed = True
    return changed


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

    # 目录版本升级：旧位掩码里没有新权限，按 UPGRADE_GRANTS 补授一次并落库。
    # 只补内置组的新增项，不动管理员对其它权限的自定义。
    try:
        stored = int((dict(rows).get(VERSION_KEY) or "0").strip() or 0)
    except ValueError:
        stored = 0
    if stored < perms_cat.CATALOG_VERSION:
        if _apply_upgrades(config, stored):
            for group_key in perms_cat.UPGRADE_GRANTS.get(perms_cat.CATALOG_VERSION, {}):
                spec = config["groups"].get(group_key)
                if spec:
                    save_group(group_key, spec["label"], spec["perms"])
        SiteSetting.objects.update_or_create(
            setting_key=VERSION_KEY,
            defaults={"setting_value": str(perms_cat.CATALOG_VERSION)},
        )

    _cache["at"] = now
    _cache["data"] = config
    return config


def group_key_for(user) -> str:
    """用户 → 身份组 key（用户指派优先，其次旧中文角色映射）。"""
    config = load_config()
    uid = getattr(user, "id", None)
    if uid and str(uid) in config["users"]:
        return config["users"][str(uid)]
    urole = urole_of(user)
    group = config["urole"].get(urole, "reporter") if urole else "reporter"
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


def has_perm(user, perm: str, obj=None) -> bool:
    """是否具备某权限；传 obj 时为**对象级**判定（对齐 Django 的 `has_perm(perm, obj)`）。

    对象级目前只有「稿件编辑」是有意义的（`docs.edit.own/any`），其余权限与具体
    对象无关，按全局判定返回——这样调用方可以统一写成 `has_perm(user, p, doc)`,
    不必自己判断哪条权限需要对象。
    """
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


# ---------------------------------------------------------------- 旧库列探测
# 旧库（与 ASP 共用）里的遗留列：`sflk` 早已不读；`urole` 只作为「中文角色→组」的输入。
# 旧站下线后可以用 `manage.py legacy drop` 把 `urole` 删掉，这里的探测会自动变 False，
# 所有写 urole 的代码路径随之失效，不需要再改一遍代码。
LEGACY_UROLE = "urole"
LEGACY_SFLK = "sflk"


def _q(name: str) -> str:
    """标识符引用：MariaDB 是反引号、PostgreSQL 是双引号。

    这里的 SQL 都不走 ORM（列可能已被 `legacy drop` 删掉），写死反引号在 PG 上会
    直接语法错误——而调用点都用 `except` 吞了异常，表现为「旧角色映射永远为空」。
    """
    return connection.ops.quote_name(name)


_legacy_cache: dict = {"at": 0.0, "columns": None}


def oauser_columns(force: bool = False) -> set[str]:
    now = time.time()
    cached = _legacy_cache["columns"]
    if cached is not None and not force and now - _legacy_cache["at"] < CACHE_TTL:
        return cached
    try:
        with connection.cursor() as cursor:
            desc = connection.introspection.get_table_description(cursor, "oauser")
        columns = {item.name for item in desc}
    except Exception:  # noqa: BLE001 —— 表/库不可用时按「仍有」处理，避免误删逻辑
        columns = {LEGACY_UROLE, LEGACY_SFLK}
    _legacy_cache["at"] = now
    _legacy_cache["columns"] = columns
    return columns


def legacy_urole_available() -> bool:
    return LEGACY_UROLE in oauser_columns()


def urole_of(user) -> str:
    """读旧库 urole（列已删 → 空串）。直接走 SQL，不依赖模型字段。

    只在「账号没有直接指派」时才会走到这里；`legacy adopt` 后基本不会触发。
    """
    uid = getattr(user, "id", None)
    if not uid or not legacy_urole_available():
        return ""
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT %s FROM %s WHERE %s = %%s"
                % (_q(LEGACY_UROLE), _q("oauser"), _q("id")),
                [uid],
            )
            row = cursor.fetchone()
    except Exception:  # noqa: BLE001
        return ""
    return (row[0] or "").strip() if row else ""


def urole_values() -> list[str]:
    """库里出现过的 urole 值（列已删 → 空列表）。供「旧角色映射」页使用。"""
    if not legacy_urole_available():
        return []
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT DISTINCT %s FROM %s WHERE %s IS NOT NULL AND %s <> ''"
                % (_q(LEGACY_UROLE), _q("oauser"), _q(LEGACY_UROLE), _q(LEGACY_UROLE))
            )
            return sorted({(row[0] or "").strip() for row in cursor.fetchall() if row[0]})
    except Exception:  # noqa: BLE001
        return []


def set_legacy_urole(uid: int, group: str) -> None:
    """共存期把组写回旧站能读的 urole；列已删时什么也不做。"""
    if not legacy_urole_available():
        return
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE %s SET %s = %%s WHERE %s = %%s"
                % (_q("oauser"), _q(LEGACY_UROLE), _q("id")),
                [legacy_urole_label(group), uid],
            )
    except Exception:  # noqa: BLE001
        pass


def legacy_urole_label(group: str) -> str:
    """新组 → 旧站能懂的 urole 中文值（共存期写回用；未知组给记者）。"""
    return {
        "admin": "管理员",
        "editor": "编辑",
        "reporter": "记者",
    }.get(group, "记者")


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
