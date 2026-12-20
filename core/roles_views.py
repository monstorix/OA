"""权限设置：身份组（= 权限集合）与按用户指派。

页面结构是「左侧纵排菜单 + 右侧内容」：左侧选一个组或一种分配方式，右侧只显示该对象，
避免把矩阵、用户表全部堆在一屏里。旧角色映射已随 MariaDB 退役移除。

授权安全约束：
- 只能管理/授予权限集不高于自身的身份组（防止越权提权）；
- 不能修改权限高于当前账号的账号；
- 不能移除当前账号自己的「权限设置」权限，且保存后全站至少保留一名可管权限的账号。
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.urls import reverse
from django.shortcuts import redirect, render

from core import permissions as perms_cat
from core import rbac
from core.permission_ui import build_permission_blocks, select_perms_from_post
from core.common import PAGE_SIZE, paginate, parse_ids, to_int
from core.decorators import require_perm
from core.forms import RoleDeleteForm, RoleGroupForm
from core.models import OAUser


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


def _manageable_rows(actor) -> list[dict]:
    """当前账号可管理的身份组（权限集不超过操作者自身）。"""
    return [
        row for row in rbac.group_list(force=True)
        if rbac.can_manage_group(actor, row["key"])
    ]


def _validate_group_perms(actor, key: str, requested: set[str],
                          creating: bool) -> str:
    actor_perms = rbac.permissions_for(actor)
    if not requested <= actor_perms:
        return "不能授予超出当前账号权限的权限。"
    if creating:
        return ""
    if not rbac.can_manage_group(actor, key):
        return "身份组不存在或当前账号无权管理该身份组。"
    actor_groups = rbac.group_keys_for(actor)
    if key in actor_groups and "roles.manage" not in requested:
        others = [item for item in actor_groups if item != key]
        if not any(rbac.group_has_perm(item, "roles.manage") for item in others):
            return "不能移除当前账号的「权限设置」权限（会失去权限管理能力）。"
    return ""


def _validate_group_delete(actor, key: str) -> str:
    if not rbac.can_manage_group(actor, key):
        return "身份组不存在或当前账号无权管理该身份组。"
    actor_groups = rbac.group_keys_for(actor)
    if key in actor_groups:
        others = [item for item in actor_groups if item != key]
        if not any(rbac.group_has_perm(item, "roles.manage") for item in others):
            return "不能删除当前账号所属的身份组（会失去权限管理能力）。"
    return ""


def _save_user_groups(request) -> str:
    """保存「按用户指派」；校验越权、自我锁定与最后权限管理员保护。"""
    actor = request.user
    manageable_keys = {row["key"] for row in _manageable_rows(actor)}
    fields = [field for field in request.POST.keys() if field.startswith("user:")]
    if not fields and request.POST.get("single"):
        return "请至少选择一个身份组。"
    changes: list[tuple[int, list[str], list[str]]] = []
    for field in fields:
        uid = to_int(field[len("user:"):], 0)
        if uid <= 0:
            continue
        values = []
        for raw in request.POST.getlist(field):
            key = str(raw or "").strip()
            if key and key not in values:
                values.append(key)
        # 兼容旧的「默认：记者」空值提交（清空显式组 → 回退 reporter）
        effective = values or ["reporter"]
        if any(key not in manageable_keys for key in effective):
            return "不能授予超出当前账号权限或无效的身份组。"
        target = OAUser.objects.filter(pk=uid).first()
        if target is None:
            continue
        if not rbac.can_manage_account(actor, target):
            return "不能修改权限高于当前账号的账号。"
        if (uid == actor.id
                and not any(rbac.group_has_perm(key, "roles.manage")
                            for key in effective)):
            return "不能把自己的账号改成没有「权限设置」权限的组（会失去管理能力）。"
        changes.append((uid, values, effective))

    change_map = {uid: effective for uid, _values, effective in changes}
    remains = False
    for user in OAUser.objects.filter(is_active=True).only("id"):
        keys = change_map.get(user.id, list(rbac.group_keys_for(user)))
        if any(rbac.group_has_perm(key, "roles.manage") for key in keys):
            remains = True
            break
    if not remains:
        return "至少保留一名能管理权限的账号。"

    if changes:
        with transaction.atomic():
            for uid, _values, effective in changes:
                rbac.set_user_groups(uid, effective)
    return ""


def _save_user_groups_bulk(request) -> str:
    """批量把所选账号统一设为指定身份组（覆盖式），复用多组授权不变量。"""
    actor = request.user
    ids = parse_ids(request.POST)
    if not ids:
        return "请先勾选要调整的账号。"
    groups = []
    for raw in request.POST.getlist("groups"):
        key = str(raw or "").strip()
        if key and key not in groups:
            groups.append(key)
    if not groups:
        return "请至少选择一个身份组。"
    manageable_keys = {row["key"] for row in _manageable_rows(actor)}
    if any(key not in manageable_keys for key in groups):
        return "不能授予超出当前账号权限或无效的身份组。"
    targets = list(OAUser.objects.filter(id__in=ids).order_by("id"))
    if not targets:
        return "请先勾选要调整的账号。"
    for target in targets:
        if not rbac.can_manage_account(actor, target):
            return "不能修改权限高于当前账号的账号。"
    if (any(target.id == actor.id for target in targets)
            and not any(rbac.group_has_perm(key, "roles.manage")
                        for key in groups)):
        return "不能把自己的账号改成没有「权限设置」权限的组（会失去管理能力）。"
    change_map = {target.id: groups for target in targets}
    remains = False
    for user in OAUser.objects.filter(is_active=True).only("id"):
        keys = change_map.get(user.id, list(rbac.group_keys_for(user)))
        if any(rbac.group_has_perm(key, "roles.manage") for key in keys):
            remains = True
            break
    if not remains:
        return "至少保留一名能管理权限的账号。"
    with transaction.atomic():
        for target in targets:
            rbac.set_user_groups(target.id, groups)
    return ""


@login_required
def roles_page(request):
    denied = require_perm(request, "roles.manage", raise_exception=True)
    if denied:
        return denied

    message = ""
    danger = False
    view = (request.GET.get("view") or "").strip()
    if view != "users":
        view = "groups"

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action in ("save_group", "new_group"):
            creating = action == "new_group"
            group_form = RoleGroupForm(request.POST, creating=creating)
            if not group_form.is_valid():
                message, danger = group_form.first_error, True
            else:
                data = group_form.cleaned_data
                requested = set(data["perm"]) | select_perms_from_post(request.POST)
                error = _validate_group_perms(
                    request.user, data["key"], requested, creating
                )
                if error:
                    message, danger = error, True
                else:
                    rbac.save_group(
                        data["key"], data["label"],
                        [] if creating else requested,
                    )
                    return redirect(
                        reverse("roles_page") + "?"
                        + urlencode({"g": data["key"],
                                     "msg": "created" if creating else "saved"})
                    )
        elif action == "delete_group":
            delete_form = RoleDeleteForm(request.POST)
            if not delete_form.is_valid():
                message, danger = delete_form.first_error, True
            else:
                key = delete_form.cleaned_data["key"]
                error = _validate_group_delete(request.user, key)
                if error:
                    message, danger = error, True
                else:
                    try:
                        rbac.delete_group(key)
                    except ValueError as exc:
                        message, danger = str(exc), True
                    else:
                        return redirect(reverse("roles_page") + "?msg=deleted")
        elif action in ("save_users", "save_users_bulk"):
            view = "users"
            error = (
                _save_user_groups_bulk(request)
                if action == "save_users_bulk"
                else _save_user_groups(request)
            )
            if error:
                message, danger = error, True
            else:
                nxt = (request.POST.get("next") or "").strip()
                if not nxt.startswith("/roles/"):
                    nxt = reverse("roles_page") + "?view=users"
                sep = "&" if "?" in nxt else "?"
                return redirect(nxt + sep + "msg=user")

    group_rows = _manageable_rows(request.user)
    groups = _groups_view(group_rows)
    group_map = {row["key"]: row for row in group_rows}

    active_key = (
        request.GET.get("g") or request.POST.get("key") or ""
    ).strip()
    if active_key not in group_map:
        active_key = groups[0]["key"] if groups else ""
    active = group_map.get(active_key) or {
        "label": "", "perms": set(), "builtin": False,
    }

    actor_perms = rbac.permissions_for(request.user)
    context = {
        "groups": groups,
        "view": view,
        "active_key": active_key,
        "active_label": active.get("label", ""),
        "active_builtin": bool(active.get("builtin")),
        "active_perms": active.get("perms", set()),
        "catalog": build_permission_blocks(
            set(active.get("perms", set())), set(actor_perms)
        ),
        "perm_count": len(perms_cat.PERM_KEYS),
        "perm_restricted": len(actor_perms) < len(perms_cat.PERM_KEYS),
        "message": message,
        "danger": danger,
    }

    if view == "users":
        kw = (request.GET.get("kw") or "").strip()
        queryset = OAUser.objects.order_by("id")
        if kw:
            queryset = queryset.filter(username__icontains=kw)
        page_users, page, total_pages, total = paginate(
            queryset, request.GET.get("page"), PAGE_SIZE
        )
        current_path = request.get_full_path()
        users_ctx = []
        for user in page_users:
            group_keys = list(rbac.group_keys_for(user))
            users_ctx.append({
                "id": user.id,
                "username": user.username or "",
                "group_keys": group_keys,
                "group_rows": [
                    {"key": key, "label": rbac.group_label(key)}
                    for key in group_keys
                ],
                "group_label": rbac.label_for(user),
                "manageable": rbac.can_manage_account(request.user, user),
                "next": current_path,
            })
        context["users"] = users_ctx
        context["current_path"] = current_path
        context["user_kw"] = kw
        context["page"] = page
        context["total_pages"] = total_pages
        context["total"] = total
        base_params = {"view": "users"}
        if kw:
            base_params["kw"] = kw
        context["page_base"] = "?" + urlencode(base_params) + "&page="

    flash = {
        "saved": "权限已保存。",
        "created": "已新建身份组。",
        "deleted": "身份组已删除，相关账号回退为「记者」。",
        "user": "用户指派已保存。",
    }.get((request.GET.get("msg") or "").strip(), "")
    context["message"] = context["message"] or flash

    return render(request, "users/roles.html", context)
