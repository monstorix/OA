"""权限设置：身份组（= 权限集合）、按用户指派、旧角色映射。

页面结构是「左侧纵排菜单 + 右侧内容」：左侧选一个组或一种分配方式，右侧只显示该对象，
避免把矩阵、映射、用户表全部堆在一屏里。

旧库 `oauser.urole` 只在尚未删除该列时才有「旧角色映射」这一项；
删列后页面自动少一块，不需要改代码。
"""

from __future__ import annotations

import re

from django.urls import reverse
from django.shortcuts import redirect, render

from core import permissions as perms_cat
from core import rbac
from core.common import to_int
from core.decorators import require_perm, role_required
from core.models import OAUser

KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{1,23}$")


def _catalog_by_group(checked: set[str]) -> list[dict]:
    # 按组名聚合到首次出现的位置。CATALOG 末尾允许追加新权限（位掩码下标
    # 不可变），但同名组必须合成一个框，否则「检索」会前后出现两次。
    blocks: list[dict] = []
    index: dict[str, dict] = {}
    for key, label, group in perms_cat.CATALOG:
        block = index.get(group)
        if block is None:
            block = {"title": group, "items": []}
            index[group] = block
            blocks.append(block)
        block["items"].append(
            {"key": key, "label": label, "checked": key in checked}
        )
    return blocks


def _groups_view(config: dict) -> list[dict]:
    ordered = sorted(
        config["groups"].items(), key=lambda kv: (not kv[1]["builtin"], kv[0])
    )
    return [
        {
            "key": key,
            "label": spec["label"],
            "builtin": spec["builtin"],
            "count": len(spec["perms"]),
        }
        for key, spec in ordered
    ]


@role_required()
def roles_page(request):
    denied = require_perm(request, "roles.manage", raise_exception=True)
    if denied:
        return denied

    message = ""
    danger = False
    legacy = rbac.legacy_urole_available()

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "save_group":
            key = (request.POST.get("key") or "").strip()
            label = (request.POST.get("label") or "").strip()
            perms = [p for p in request.POST.getlist("perm") if p in perms_cat.ALL_PERMS]
            if key in perms_cat.DEFAULT_GROUPS or KEY_RE.match(key or ""):
                rbac.save_group(key, label or key, perms)
                return redirect("/roles/?g=%s&msg=saved" % key)
            message = "组标识只能用小写字母、数字、下划线或短横线（2–24 位）。"
            danger = True
        elif action == "new_group":
            key = (request.POST.get("key") or "").strip().lower()
            label = (request.POST.get("label") or "").strip()
            if not KEY_RE.match(key or ""):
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
                return redirect(reverse("roles_page") + "?msg=deleted")
        elif action == "save_uroles" and legacy:
            for field, value in request.POST.items():
                if field.startswith("urole:"):
                    rbac.set_urole_group(field[len("urole:"):], (value or "").strip())
            return redirect(reverse("roles_page") + "?view=urole&msg=urole")
        elif action == "save_users":
            for field, value in request.POST.items():
                if field.startswith("user:"):
                    uid = to_int(field[len("user:"):], 0)
                    if uid > 0:
                        rbac.set_user_group(uid, (value or "").strip())
            return redirect(reverse("roles_page") + "?view=users&msg=user")

    config = rbac.load_config(force=True)
    groups = _groups_view(config)

    # 左侧菜单当前项：view=groups（默认）/ users / urole
    view = (request.GET.get("view") or "").strip()
    if view not in ("users", "urole"):
        view = "groups"
    if view == "urole" and not legacy:
        view = "groups"

    active_key = (request.GET.get("g") or "").strip()
    if active_key not in config["groups"]:
        active_key = groups[0]["key"] if groups else ""
    active = config["groups"].get(active_key) or {"label": "", "perms": set(), "builtin": False}

    context = {
        "groups": groups,
        "legacy": legacy,
        "view": view,
        "active_key": active_key,
        "active_label": active.get("label", ""),
        "active_builtin": bool(active.get("builtin")),
        "active_perms": active.get("perms", set()),
        "catalog": _catalog_by_group(set(active.get("perms", set()))),
        "perm_count": len(perms_cat.PERM_KEYS),
        "message": message,
        "danger": danger,
    }

    if view == "users":
        context["users"] = [
            {
                "id": user.id,
                "username": user.username or "",
                "group_key": rbac.group_key_for(user),
                "group_label": config["groups"].get(user.role, {}).get("label", user.role),
                "override": config["users"].get(str(user.id), ""),
            }
            for user in OAUser.objects.order_by("id")[:300]
        ]
    elif view == "urole":
        urole_values = sorted(set(rbac.urole_values()) | set(config["urole"].keys()))
        context["uroles"] = [
            {"name": name, "group": config["urole"].get(name, "")}
            for name in urole_values
        ]

    flash = {
        "saved": "权限已保存。",
        "created": "已新建身份组。",
        "deleted": "身份组已删除，相关账号回退为「记者」。",
        "urole": "旧角色映射已保存。",
        "user": "用户指派已保存。",
    }.get((request.GET.get("msg") or "").strip(), "")
    if view == "urole" and (request.GET.get("msg") or "") == "urole":
        context["message"] = flash
        context["danger"] = False
    else:
        context["message"] = context["message"] or flash

    return render(request, "users/roles.html", context)
