"""权限设置：身份组（= 权限集合）与按用户指派。

页面结构是「左侧纵排菜单 + 右侧内容」：左侧选一个组或一种分配方式，右侧只显示该对象，
避免把矩阵、用户表全部堆在一屏里。旧角色映射已随 MariaDB 退役移除。
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.urls import reverse
from django.shortcuts import redirect, render

from core import permissions as perms_cat
from core import rbac
from core.common import to_int
from core.decorators import require_perm
from core.forms import RoleDeleteForm, RoleGroupForm
from core.models import OAUser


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


def _groups_view(groups: list[dict]) -> list[dict]:
    ordered = sorted(groups, key=lambda row: (not row["builtin"], row["key"]))
    return [
        {
            "key": row["key"],
            "label": row["label"],
            "builtin": row["builtin"],
            "count": len(row["perms"]),
        }
        for row in ordered
    ]


@login_required
def roles_page(request):
    denied = require_perm(request, "roles.manage", raise_exception=True)
    if denied:
        return denied

    message = ""
    danger = False

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action in ("save_group", "new_group"):
            creating = action == "new_group"
            group_form = RoleGroupForm(request.POST, creating=creating)
            if not group_form.is_valid():
                message, danger = group_form.first_error, True
            else:
                data = group_form.cleaned_data
                rbac.save_group(
                    data["key"], data["label"],
                    [] if creating else data["perm"],
                )
                return redirect(
                    reverse("roles_page") + "?"
                    + urlencode({"g": data["key"], "msg": "created" if creating else "saved"})
                )
        elif action == "delete_group":
            delete_form = RoleDeleteForm(request.POST)
            if not delete_form.is_valid():
                message, danger = delete_form.first_error, True
            else:
                try:
                    rbac.delete_group(delete_form.cleaned_data["key"])
                except ValueError as exc:
                    message, danger = str(exc), True
                else:
                    return redirect(reverse("roles_page") + "?msg=deleted")
        elif action == "save_users":
            for field, value in request.POST.items():
                if field.startswith("user:"):
                    uid = to_int(field[len("user:"):], 0)
                    if uid > 0:
                        rbac.set_user_group(uid, (value or "").strip())
            return redirect(reverse("roles_page") + "?view=users&msg=user")

    group_rows = rbac.group_list(force=True)
    groups = _groups_view(group_rows)
    group_map = {row["key"]: row for row in group_rows}

    # 左侧菜单当前项：view=groups（默认）/ users
    view = (request.GET.get("view") or "").strip()
    if view != "users":
        view = "groups"

    active_key = (request.GET.get("g") or "").strip()
    if active_key not in group_map:
        active_key = groups[0]["key"] if groups else ""
    active = group_map.get(active_key) or {"label": "", "perms": set(), "builtin": False}

    context = {
        "groups": groups,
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
                "group_label": rbac.label_for(user),
                "override": rbac.assigned_group_key(user.id),
            }
            for user in OAUser.objects.order_by("id")[:300]
        ]

    flash = {
        "saved": "权限已保存。",
        "created": "已新建身份组。",
        "deleted": "身份组已删除，相关账号回退为「记者」。",
        "user": "用户指派已保存。",
    }.get((request.GET.get("msg") or "").strip(), "")
    context["message"] = context["message"] or flash

    return render(request, "users/roles.html", context)
