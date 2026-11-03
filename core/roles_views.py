"""身份组与权限（原「角色」）：管理员在此定义组、勾选权限、做映射。

设计要点：
- 授权单位是**权限**（`core.permissions.CATALOG`），组只是权限的集合；
- 旧库 `oauser.urole`（中文角色名）保持不动，只维护「中文角色 → 组」的映射；
- 单个用户可以额外直接指派到某个组（优先于角色映射）；
- 全部配置写入 `site_settings`（`rbac_*` 键），不新增表、不改旧库结构。
"""

from __future__ import annotations

from django.shortcuts import redirect, render

from core import permissions as perms_cat
from core import rbac
from core.common import to_int
from core.decorators import require_perm, role_required
from core.models import OAUser

KEY_RE = r"^[a-z][a-z0-9_-]{1,23}$"


def _ok_key(key: str) -> bool:
    import re

    return bool(re.match(KEY_RE, key or ""))


def _catalog_by_group(checked: set[str]) -> list[dict]:
    """权限目录按「稿件/检索/…」分组，供模板渲染勾选矩阵。"""
    blocks: list[dict] = []
    for key, label, group in perms_cat.CATALOG:
        if not blocks or blocks[-1]["title"] != group:
            blocks.append({"title": group, "items": []})
        blocks[-1]["items"].append(
            {"key": key, "label": label, "checked": key in checked}
        )
    return blocks


@role_required()
def roles_page(request):
    denied = require_perm(request, "roles.manage")
    if denied:
        return denied

    message = ""
    danger = False

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "save_group":
            key = (request.POST.get("key") or "").strip()
            label = (request.POST.get("label") or "").strip()
            perms = [p for p in request.POST.getlist("perm") if p in perms_cat.ALL_PERMS]
            if key in perms_cat.DEFAULT_GROUPS or _ok_key(key):
                rbac.save_group(key, label or key, perms)
                return redirect("/roles/?g=%s&msg=saved" % key)
            message = "组标识只能用小写字母、数字、下划线或短横线（2–24 位）。"
            danger = True
        elif action == "new_group":
            key = (request.POST.get("key") or "").strip().lower()
            label = (request.POST.get("label") or "").strip()
            if not _ok_key(key):
                message = "组标识只能用小写字母、数字、下划线或短横线（2–24 位）。"
                danger = True
            elif key in rbac.load_config(force=True)["groups"]:
                message = "该组标识已存在。"
                danger = True
            else:
                rbac.save_group(key, label or key, [])
                return redirect("/roles/?g=%s&msg=created" % key)
        elif action == "delete_group":
            key = (request.POST.get("key") or "").strip()
            if key in perms_cat.DEFAULT_GROUPS:
                message = "内置组不能删除，只能调整权限。"
                danger = True
            else:
                rbac.delete_group(key)
                return redirect("/roles/?msg=deleted")
        elif action == "save_uroles":
            for field, value in request.POST.items():
                if field.startswith("urole:"):
                    rbac.set_urole_group(field[len("urole:"):], (value or "").strip())
            return redirect("/roles/?msg=urole")
        elif action == "save_users":
            for field, value in request.POST.items():
                if field.startswith("user:"):
                    uid = to_int(field[len("user:"):], 0)
                    if uid > 0:
                        rbac.set_user_group(uid, (value or "").strip())
            return redirect("/roles/?msg=user")

    config = rbac.load_config(force=True)
    groups = []
    for key, spec in sorted(
        config["groups"].items(), key=lambda kv: (not kv[1]["builtin"], kv[0])
    ):
        groups.append({
            "key": key,
            "label": spec["label"],
            "builtin": spec["builtin"],
            "count": len(spec["perms"]),
            "label_dirty": spec["label"] != key,
        })

    active_key = (request.GET.get("g") or "").strip()
    if active_key not in config["groups"]:
        active_key = groups[0]["key"] if groups else ""
    active = config["groups"].get(active_key) or {"label": "", "perms": set(), "builtin": False}

    # 旧角色：库里实际出现过的 + 默认映射里列出的
    urole_values = sorted({
        (value or "").strip()
        for value in OAUser.objects.values_list("urole", flat=True)
        if (value or "").strip()
    } | set(config["urole"].keys()))
    uroles = [
        {"name": name, "group": config["urole"].get(name, ""),
         "fallback": name not in config["urole"]}
        for name in urole_values
    ]

    users = []
    for user in OAUser.objects.order_by("id")[:200]:
        override = config["users"].get(str(user.id), "")
        group_key = rbac.group_key_for(user)
        users.append({
            "id": user.id,
            "username": user.username or "",
            "urole": (user.urole or "").strip() or "—",
            "group_key": group_key,
            "group_label": config["groups"].get(group_key, {}).get("label", group_key),
            "override": override,
        })

    messages = {
        "saved": "组「%s」的权限已保存。" % active.get("label", ""),
        "created": "已新建组。",
        "deleted": "组已删除（引用它的用户回退到角色映射）。",
        "urole": "旧角色映射已保存。",
        "user": "用户指派已保存。",
    }
    flash = messages.get((request.GET.get("msg") or "").strip(), "")

    return render(
        request,
        "users/roles.html",
        {
            "groups": groups,
            "active_key": active_key,
            "active_label": active.get("label", ""),
            "active_builtin": bool(active.get("builtin")),
            "active_perms": active.get("perms", set()),
            "catalog": _catalog_by_group(set(active.get("perms", set()))),
            "uroles": uroles,
            "users": users,
            "message": message or flash,
            "danger": danger,
            "perm_count": len(perms_cat.PERM_KEYS),
        },
    )
