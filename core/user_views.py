"""管理中心：用户管理与站点设置（仅管理员）。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from urllib.parse import urlencode

from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q
from django.urls import reverse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from core import doclist, extension_signing, rbac, siteconfig, syslog, themes
from core.auth import hash_password
from core.forms import UserBatchCreateForm, UserCreateForm, UserEditForm
from core.decorators import require_perm
from core.sysinfo import environment
from core.models import (
    Doc,
    DocEditLock,
    DocEditTabLock,
    DocReporter,
    OAUser,
    Rundown,
    SystemLog,
    Tag,
)
from core.siteconfig import score_total, site_name
from core.common import PAGE_SIZE, paginate, parse_ids, to_int

ROLE_TAG = {"admin": "theme-danger", "editor": "theme-info", "reporter": "theme-success"}

def _groups() -> list[dict]:
    """可选身份组（来自 /roles/ 的配置）。"""
    return [{"key": row["key"], "label": row["label"]} for row in rbac.group_list()]

def _assignable_groups(user) -> list[dict]:
    """当前账号可授予的身份组：权限集不高于操作者的组。"""
    return [
        row for row in _groups()
        if rbac.can_manage_group(user, row["key"])
    ]

def _default_groups(groups: list[dict]) -> list[str]:
    keys = {row["key"] for row in groups}
    if "reporter" in keys:
        return ["reporter"]
    return [groups[0]["key"]] if groups else []

def _admin_count(exclude_uid: int = 0) -> int:
    """还有几个账号能管权限（用于“至少保留一名”守卫）。"""
    uids = rbac.active_user_ids_with_perm("roles.manage")
    if exclude_uid:
        uids.discard(int(exclude_uid))
    return len(uids)


def _admin_guard(request, perm: str = "users.manage"):
    """管理员页面的统一入口：不再判断中文角色，改看权限。"""
    return require_perm(request, perm, raise_exception=True)

@login_required
def manage_home(request):
    """管理概览：状态摘要、运行环境与系统动态。"""
    denied = _admin_guard(request, "sysinfo.view")
    if denied:
        return denied
    doc_agg = Doc.objects.aggregate(
        doc_count=Count("id"),
        pending_count=Count("id", filter=Q(status=0) | Q(status__isnull=True)),
        cold_count=Count("id", filter=Q(pool=1)),
        recycle_count=Count("id", filter=Q(deleted_at__isnull=False)),
    )
    logs_24h = SystemLog.objects.filter(
        created_at__gte=datetime.now() - timedelta(hours=24)
    ).count()
    can = lambda perm: rbac.has_perm(request.user, perm)  # noqa: E731
    attention = [
        {
            "label": "未审 / 审核中稿件",
            "value": doc_agg["pending_count"],
            "hint": "等待编辑审核或处于多阶段审核中",
            "icon": "bi-hourglass-split",
            "tone": "warning" if doc_agg["pending_count"] else "success",
            "url": (reverse("docs_list") + "?scope=all&status=0&pool=all")
            if can("docs.view") else "",
        },
        {
            "label": "回收站待处理",
            "value": doc_agg["recycle_count"],
            "hint": "软删后仍可还原或彻底清理的稿件",
            "icon": "bi-trash3",
            "tone": "danger" if doc_agg["recycle_count"] else "secondary",
            "url": reverse("recycle_view") if can("docs.recycle.view") else "",
        },
        {
            "label": "冷备存储池稿件",
            "value": doc_agg["cold_count"],
            "hint": "已移入冷备的归档稿件，可按需还原热区",
            "icon": "bi-archive",
            "tone": "info",
            "url": reverse("archive_view") if can("docs.archive.manage") else "",
        },
        {
            "label": "近 24 小时系统操作",
            "value": logs_24h,
            "hint": "站点、账号、资源、存储池与集成变更",
            "icon": "bi-activity",
            "tone": "secondary",
            "url": reverse("system_logs"),
        },
    ]
    return render(
        request,
        "core/manage.html",
        {
            "doc_count": doc_agg["doc_count"],
            "pending_count": doc_agg["pending_count"],
            "cold_count": doc_agg["cold_count"],
            "recycle_count": doc_agg["recycle_count"],
            "logs_24h": logs_24h,
            "attention": attention,
            "user_count": OAUser.objects.count(),
            "tag_count": Tag.objects.count(),
            "rundown_count": Rundown.objects.count(),
            "env": environment(),
            "recent_logs": syslog.recent_logs(6),
        },
    )

def _store_bulk_result(request, *, summary: str, details: list[dict],
                       tone: str = "success"):
    """把批量操作结果放进一次性会话，重定向后由账号列表展示并立即清除。"""
    details = list(details or [])
    request.session["user_bulk_result"] = {
        "summary": summary,
        "tone": tone,
        "details": details[:30],
        "more": max(0, len(details) - 30),
    }
    return redirect(reverse("user_list") + "?msg=bulk")


@login_required
def user_list(request):
    denied = _admin_guard(request)
    if denied:
        return denied

    groups = _assignable_groups(request.user)
    default_groups = _default_groups(groups)
    batch_error = ""
    batch_form = {"usernames": "", "groups": default_groups}
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action != "create_users":
            return redirect("user_list")
        form_obj = UserBatchCreateForm(request.POST, groups=groups)
        if form_obj.is_valid():
            data = form_obj.cleaned_data
            raw_password = (data.get("password") or "").strip()
            names = form_obj.usernames_clean
            try:
                with transaction.atomic():
                    for name in names:
                        user = OAUser.objects.create_user(
                            username=name, password=raw_password
                        )
                        rbac.set_user_groups(user.id, data["groups"])
                    syslog.log_event(
                        actor=request.user, category="user",
                        action="user.bulk_create",
                        summary="批量新增 %d 个账号：%s" % (
                            len(names), "、".join(names)
                        ),
                        target_type="user",
                        detail={"usernames": names, "groups": data["groups"]},
                    )
            except IntegrityError:
                batch_error = "创建失败：用户名可能刚被其他管理员占用，请检查后重试。"
            else:
                return redirect(
                    reverse("user_list") + "?"
                    + urlencode({"msg": "batch_created", "n": len(names)})
                )
        else:
            batch_error = form_obj.first_error
        posted_groups = (
            request.POST.getlist("groups") or request.POST.getlist("group")
        )
        batch_form = {
            "usernames": request.POST.get("usernames") or "",
            "groups": posted_groups or default_groups,
        }

    kw = (request.GET.get("kw") or "").strip()
    queryset = OAUser.objects.all()
    if kw:
        queryset = queryset.filter(username__icontains=kw)
    users, page, total_pages, total = paginate(
        queryset.order_by("id"), request.GET.get("page"), PAGE_SIZE
    )

    doc_counts: dict[int, dict] = {}
    bind_counts: dict[int, int] = {}
    if users:
        user_ids = [u.id for u in users]
        for row in (
            Doc.objects.filter(reporter_id__in=user_ids)
            .values("reporter_id")
            .annotate(
                total=Count("id"),
                hot=Count("id", filter=Q(deleted_at__isnull=True, pool=0)),
                cold=Count("id", filter=Q(deleted_at__isnull=True, pool=1)),
            )
        ):
            doc_counts[row["reporter_id"]] = row
        for row in (
            DocReporter.objects.filter(user_id__in=user_ids)
            .values("user_id")
            .annotate(total=Count("doc"))
        ):
            bind_counts[row["user_id"]] = int(row["total"] or 0)

    messages = {
        "created": "用户已创建。",
        "saved": "用户资料已保存。",
        "deleted": "用户已删除。",
        "missing": "用户不存在。",
        "inuse": "该用户仍关联稿件（主记者或合作记者），请先在稿件中改派后再删除。",
        "self": "不能删除当前登录账号。",
        "lastadmin": "至少保留一名能管理权限的账号。",
        "no_selection": "请先勾选要处理的账号。",
        "denied": "无权操作权限高于当前账号的账号。",
        "no_group": "当前账号没有可授予的身份组，无法新增账号。",
    }
    msg_key = (request.GET.get("msg") or "").strip()
    message = messages.get(msg_key, "")
    if msg_key == "batch_created":
        message = "已创建 %d 个账号。" % to_int(request.GET.get("n"), 0)
    bulk_result = request.session.pop("user_bulk_result", None)
    if bulk_result:
        message = ""

    base = "?" + urlencode({"kw": kw}) + "&page=" if kw else "?page="
    rows = []
    for u in users:
        group_keys = rbac.group_keys_for(u)
        group_rows = [
            {
                "key": key,
                "label": rbac.group_label(key),
                "role_class": ROLE_TAG.get(key, "theme-secondary"),
            }
            for key in group_keys
        ]
        stat = doc_counts.get(u.id, {})
        doc_count = int(stat.get("total") or 0)
        bind_count = bind_counts.get(u.id, 0)
        can_manage = rbac.can_manage_account(request.user, u)
        rows.append({
            "id": u.id,
            "username": u.username or "",
            "group_key": group_keys[0] if group_keys else "reporter",
            "group_label": rbac.label_for(u),
            "groups": group_rows[:2],
            "extra_groups": max(0, len(group_rows) - 2),
            "role_class": (
                ROLE_TAG.get(group_keys[0], "theme-secondary")
                if group_keys else "theme-secondary"
            ),
            "doc_count": doc_count,
            "hot_count": int(stat.get("hot") or 0),
            "cold_count": int(stat.get("cold") or 0),
            "bind_count": bind_count,
            "can_manage": can_manage,
            "can_delete": (
                u.id != request.user.id and can_manage
                and doc_count == 0 and bind_count == 0
            ),
            "is_self": u.id == request.user.id,
        })
    return render(
        request,
        "users/list.html",
        {
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "kw": kw,
            "page_base": base,
            "role_tag": ROLE_TAG,
            "groups": groups,
            "message": message,
            "bulk_result": bulk_result,
            "batch_error": batch_error,
            "batch_form": batch_form,
            "can_archive_data": rbac.has_perm(request.user, "docs.archive.manage"),
            "self_id": request.user.id,
        },
    )

@login_required
def user_new(request):
    denied = _admin_guard(request)
    if denied:
        return denied
    error = ""
    groups = _assignable_groups(request.user)
    default_groups = _default_groups(groups)
    form = {
        "username": "", "groups": default_groups, "password": "", "password2": "",
    }
    if request.method == "POST":
        posted_groups = (
            request.POST.getlist("groups") or request.POST.getlist("group")
        )
        form = {
            "username": (request.POST.get("username") or "").strip(),
            "groups": posted_groups or default_groups,
            "password": request.POST.get("password") or "",
            "password2": request.POST.get("password2") or "",
        }
        # Forms 试点：校验集中在 core.forms.UserCreateForm，视图只处理成功分支
        form_obj = UserCreateForm(request.POST, groups=groups)
        if form_obj.is_valid():
            data = form_obj.cleaned_data
            with transaction.atomic():
                user = OAUser.objects.create(
                    username=data["username"],
                    password=hash_password(data["password"].strip()),
                )
                rbac.set_user_groups(user.id, data["groups"])
                syslog.log_event(
                    actor=request.user, category="user", action="user.create",
                    summary="新增账号「%s」" % data["username"],
                    target_type="user", target_id=user.id,
                    target_label=data["username"],
                    detail={"groups": data["groups"]},
                )
            return redirect(reverse("user_list") + "?msg=created")
        error = form_obj.first_error
    return render(
        request,
        "users/form.html",
        {"error": error, "form": form, "groups": groups, "target": None, "is_self": False},
    )

@login_required
def user_edit(request, uid: int):
    denied = _admin_guard(request)
    if denied:
        return denied
    target = OAUser.objects.filter(pk=uid).first()
    if target is None:
        return redirect(reverse("user_list") + "?msg=missing")
    if not rbac.can_manage_account(request.user, target):
        return redirect(reverse("user_list") + "?msg=denied")
    error = ""
    groups = _assignable_groups(request.user)
    current_groups = rbac.group_keys_for(target)
    form = {
        "username": target.username or "",
        "groups": list(current_groups),
        "password": "",
        "password2": "",
    }
    is_self = target.id == request.user.id
    if request.method == "POST":
        posted_groups = (
            request.POST.getlist("groups") or request.POST.getlist("group")
        )
        form = {
            "username": (request.POST.get("username") or "").strip(),
            "groups": posted_groups or list(current_groups),
            "password": request.POST.get("password") or "",
            "password2": request.POST.get("password2") or "",
        }
        form_obj = UserEditForm(
            request.POST,
            groups=groups,
            target=target,
            is_self=is_self,
            current_groups=current_groups,
            admin_count_without_target=_admin_count(exclude_uid=target.id),
            role_capable_groups={
                g["key"] for g in groups
                if rbac.group_has_perm(g["key"], "roles.manage")
            },
        )
        if form_obj.is_valid():
            data = form_obj.cleaned_data
            values = {"username": data["username"]}
            password = (data.get("password") or "").strip()
            password_changed = bool(password)
            if password_changed:
                values["password"] = hash_password(password)
                # 改密后旧会话全部失效；自己的当前会话在下面单独续期。
                values["session_version"] = F("session_version") + 1
            old_username = target.username or ("#%d" % target.id)
            old_groups = list(current_groups)
            new_groups = list(data["groups"])
            changes = []
            if data["username"] != old_username:
                changes.append("用户名「%s」→「%s」" % (old_username, data["username"]))
            if password_changed:
                changes.append("重设密码")
            if sorted(old_groups) != sorted(new_groups):
                old_label = "、".join(rbac.group_label(k) for k in old_groups) or "未分组"
                new_label = "、".join(rbac.group_label(k) for k in new_groups) or "未分组"
                changes.append("身份组「%s」→「%s」" % (old_label, new_label))
            with transaction.atomic():
                OAUser.objects.filter(pk=target.id).update(**values)
                rbac.set_user_groups(target.id, new_groups)
                if changes:
                    syslog.log_event(
                        actor=request.user, category="user", action="user.update",
                        summary="编辑账号「%s」：%s" % (old_username, "、".join(changes)),
                        target_type="user", target_id=target.id,
                        target_label=data["username"],
                        detail={
                            "username_before": old_username,
                            "username_after": data["username"],
                            "password_changed": password_changed,
                            "groups_before": old_groups,
                            "groups_after": new_groups,
                        },
                    )
            if is_self:
                updated_user = OAUser.objects.get(pk=target.id)
                request.user = updated_user
                if password_changed:
                    update_session_auth_hash(request, updated_user)
            return redirect(reverse("user_list") + "?msg=saved")
        error = form_obj.first_error
    return render(
        request,
        "users/form.html",
        {
            "error": error,
            "form": form,
            "groups": groups,
            "target": target,
            "is_self": is_self,
        },
    )

@login_required
def user_delete(request, uid: int):
    denied = _admin_guard(request)
    if denied:
        return denied
    if request.method != "POST":
        return redirect("user_list")
    target = OAUser.objects.filter(pk=uid).first()
    if target is None:
        return redirect(reverse("user_list") + "?msg=missing")
    if target.id == request.user.id:
        return redirect(reverse("user_list") + "?msg=self")
    if not rbac.can_manage_account(request.user, target):
        return redirect(reverse("user_list") + "?msg=denied")
    if rbac.has_perm(target, "roles.manage") and _admin_count(exclude_uid=target.id) <= 0:
        return redirect(reverse("user_list") + "?msg=lastadmin")
    doc_count = Doc.objects.filter(reporter_id=target.id).count()
    bind_count = DocReporter.objects.filter(user_id=target.id).count()
    if doc_count or bind_count:
        return redirect(reverse("user_list") + "?msg=inuse")
    target_label = target.username or ("#%d" % target.id)
    target_groups = list(rbac.group_keys_for(target))
    with transaction.atomic():
        DocEditLock.objects.filter(user_id=target.id).delete()
        DocEditTabLock.objects.filter(user_id=target.id).delete()
        OAUser.objects.filter(pk=target.id).delete()
        syslog.log_event(
            actor=request.user, category="user", action="user.delete",
            summary="删除账号「%s」" % target_label,
            target_type="user", target_id=target.id, target_label=target_label,
            detail={"groups": target_groups},
        )
    return redirect(reverse("user_list") + "?msg=deleted")

@login_required
@require_POST
def user_bulk(request):
    """账号列表批量动作：归档/还原所选账号的稿件，或批量删除账号。"""
    denied = _admin_guard(request)
    if denied:
        return denied
    action = (request.POST.get("action") or "").strip()
    if action not in ("archive", "restore", "delete_users"):
        return redirect("user_list")
    ids = parse_ids(request.POST.getlist("ids"))
    if not ids:
        return redirect(reverse("user_list") + "?msg=no_selection")
    if action in ("archive", "restore"):
        # 账号管理归档会改稿件冷备状态，须同时具备存储池管理权限。
        require_perm(request, "docs.archive.manage", raise_exception=True)
    selected = list(OAUser.objects.filter(id__in=ids).order_by("id"))
    if not selected:
        return redirect(reverse("user_list") + "?msg=no_selection")

    if action in ("archive", "restore"):
        into_pool = action == "archive"
        verb = "归档" if into_pool else "还原"
        now = datetime.now()
        unmanageable_ids = {
            user.id for user in selected
            if not rbac.can_manage_account(request.user, user)
        }
        details: list[dict] = []
        affected_ids: list[int] = []
        changed = 0
        with transaction.atomic():
            for user in selected:
                name = user.username or ("#%d" % user.id)
                if user.id in unmanageable_ids:
                    details.append({
                        "name": name, "ok": False,
                        "note": "权限高于当前账号，不能操作",
                    })
                    continue
                qs = Doc.objects.filter(
                    reporter_id=user.id,
                    deleted_at__isnull=True,
                    pool=0 if into_pool else 1,
                )
                if into_pool:
                    n = qs.update(pool=1, pool_at=now)
                else:
                    n = qs.update(pool=0, pool_at=None)
                if n:
                    changed += n
                    affected_ids.append(user.id)
                    details.append({
                        "name": name, "ok": True,
                        "note": "已%s %d 篇" % (verb, n),
                    })
                else:
                    details.append({
                        "name": name, "ok": False,
                        "note": "无%s稿件" % ("热区" if into_pool else "冷备"),
                    })
            if changed:
                doclist.log_pool_op(
                    request.user, action, mode="reporter",
                    cond_text="账号管理批量%s" % verb,
                    doc_count=changed, reporter_ids=affected_ids,
                )
        skipped_no_docs = len(selected) - len(affected_ids) - len(unmanageable_ids)
        summary = "已为 %d 个账号%s %d 篇稿件。" % (
            len(affected_ids), verb, changed
        )
        if unmanageable_ids:
            summary += " 跳过 %d 个权限高于当前账号的账号。" % len(unmanageable_ids)
        if skipped_no_docs:
            summary += " 跳过 %d 个无待处理稿件的账号。" % skipped_no_docs
        return _store_bulk_result(
            request, summary=summary, details=details,
            tone="success" if changed else "warning",
        )

    # 批量删除：逐账号做与单删一致的守卫，可删除的才删，其余带回原因。
    selected_ids = [u.id for u in selected]
    in_use_ids = set(
        Doc.objects.filter(reporter_id__in=selected_ids)
        .values_list("reporter_id", flat=True)
    ) | set(
        DocReporter.objects.filter(user_id__in=selected_ids)
        .values_list("user_id", flat=True)
    )
    unmanageable_ids = {
        u.id for u in selected
        if not rbac.can_manage_account(request.user, u)
    }
    role_managers = rbac.active_user_ids_with_perm("roles.manage")
    selected_role_removal = {
        u.id for u in selected
        if u.id != request.user.id
        and u.id not in in_use_ids
        and u.id not in unmanageable_ids
        and rbac.has_perm(u, "roles.manage")
    }
    protect_roles = bool(role_managers) and not (
        role_managers - selected_role_removal
    )
    to_delete: list[OAUser] = []
    details = []
    for user in selected:
        name = user.username or ("#%d" % user.id)
        if user.id == request.user.id:
            details.append({"name": name, "ok": False, "note": "当前登录账号不能删除"})
        elif user.id in unmanageable_ids:
            details.append({
                "name": name, "ok": False,
                "note": "权限高于当前账号，不能删除",
            })
        elif user.id in in_use_ids:
            details.append({
                "name": name, "ok": False,
                "note": "仍关联稿件（主记或参与），请先改派",
            })
        elif protect_roles and rbac.has_perm(user, "roles.manage"):
            details.append({
                "name": name, "ok": False,
                "note": "至少保留一名能管理权限的账号",
            })
        else:
            to_delete.append(user)
            details.append({"name": name, "ok": True, "note": "已删除"})
    deleted_ids = [u.id for u in to_delete]
    if deleted_ids:
        deleted_names = [u.username or ("#%d" % u.id) for u in to_delete]
        with transaction.atomic():
            DocEditLock.objects.filter(user_id__in=deleted_ids).delete()
            DocEditTabLock.objects.filter(user_id__in=deleted_ids).delete()
            OAUser.objects.filter(id__in=deleted_ids).delete()
            syslog.log_event(
                actor=request.user, category="user", action="user.bulk_delete",
                summary="批量删除 %d 个账号：%s" % (
                    len(deleted_ids), "、".join(deleted_names)
                ),
                target_type="user",
                detail={"user_ids": deleted_ids, "usernames": deleted_names},
            )
    skipped = len(selected) - len(deleted_ids)
    summary = "已删除 %d 个账号。" % len(deleted_ids)
    if skipped:
        summary += " 跳过 %d 个账号。" % skipped
    return _store_bulk_result(
        request, summary=summary, details=details,
        tone="success" if deleted_ids else "warning",
    )


@login_required
def site_settings(request):
    denied = _admin_guard(request, "site.manage")
    if denied:
        return denied
    message = ""
    danger = False
    old_name = site_name()
    old_score = score_total()
    name_value = old_name
    score_value = old_score
    tabs = ("basic", "theme", "logo", "login", "signing")
    active_tab = (request.GET.get("tab") or "").strip()
    if active_tab not in tabs:
        active_tab = "basic"

    if request.method == "POST":
        action = (request.POST.get("action") or "info").strip()
        if action in ("logo", "logo_clear"):
            active_tab = "logo"
        elif action in ("bg_preset", "bg_upload", "bg_clear"):
            active_tab = "login"
        elif action == "theme":
            active_tab = "theme"
        else:
            active_tab = "basic"
        if action == "logo":
            url, err = siteconfig.save_brand_image(
                request.FILES.get("logo"), "logo", allow_svg=True
            )
            if err:
                message, danger = err, True
            else:
                old = siteconfig.site_logo()
                with transaction.atomic():
                    siteconfig.set_site_values({"logo": url})
                    syslog.log_event(
                        actor=request.user, category="site",
                        action="site.logo.update",
                        summary="更新站点 Logo",
                        target_type="site", target_label="站点 Logo",
                        detail={"logo": url, "logo_before": old},
                    )
                siteconfig.drop_brand_image(old)
                message = "站点 Logo 已更新。"
        elif action == "logo_clear":
            old = siteconfig.site_logo()
            with transaction.atomic():
                siteconfig.set_site_values({"logo": ""})
                syslog.log_event(
                    actor=request.user, category="site",
                    action="site.logo.clear",
                    summary="恢复默认站点图标",
                    target_type="site", target_label="站点 Logo",
                    detail={"logo_before": old},
                )
            siteconfig.drop_brand_image(old)
            message = "已恢复默认站点图标。"
        elif action == "bg_preset":
            preset = (request.POST.get("preset") or "").strip()
            if preset not in siteconfig.PRESET_BACKGROUNDS:
                message, danger = "预设背景无效", True
            else:
                old = siteconfig.login_bg_value()
                label = siteconfig.PRESET_BACKGROUNDS[preset][0]
                with transaction.atomic():
                    siteconfig.set_site_values({"login_bg": "preset:" + preset})
                    syslog.log_event(
                        actor=request.user, category="site",
                        action="site.background.update",
                        summary="更新登录页背景：预设「%s」" % label,
                        target_type="site", target_label="登录页背景",
                        detail={"preset": preset, "login_bg_before": old},
                    )
                siteconfig.drop_brand_image(old)
                message = "登录页背景已更新。"
        elif action == "bg_upload":
            url, err = siteconfig.save_brand_image(request.FILES.get("login_bg"), "login-bg")
            if err:
                message, danger = err, True
            else:
                old = siteconfig.login_bg_value()
                with transaction.atomic():
                    siteconfig.set_site_values({"login_bg": url})
                    syslog.log_event(
                        actor=request.user, category="site",
                        action="site.background.update",
                        summary="上传登录页背景",
                        target_type="site", target_label="登录页背景",
                        detail={"login_bg": url, "login_bg_before": old},
                    )
                siteconfig.drop_brand_image(old)
                message = "登录页背景已更新。"
        elif action == "bg_clear":
            old = siteconfig.login_bg_value()
            with transaction.atomic():
                siteconfig.set_site_values({"login_bg": ""})
                syslog.log_event(
                    actor=request.user, category="site",
                    action="site.background.clear",
                    summary="恢复默认登录页背景",
                    target_type="site", target_label="登录页背景",
                    detail={"login_bg_before": old},
                )
            siteconfig.drop_brand_image(old)
            message = "已恢复默认背景。"
        elif action == "theme":
            key = (request.POST.get("theme") or "").strip()
            if not themes.valid(key):
                message, danger = "配色主题无效", True
            else:
                label = themes.theme(key)["label"]
                with transaction.atomic():
                    siteconfig.set_site_values({"theme": key})
                    syslog.log_event(
                        actor=request.user, category="site",
                        action="site.theme.update",
                        summary="切换站点配色为「%s」" % label,
                        target_type="site", target_label="站点配色",
                        detail={"theme": key},
                    )
                message = "站点配色已更新为「%s」。" % label
        else:
            name_value = (request.POST.get("site_name") or "").strip()
            score_raw = (request.POST.get("score_total") or "").strip()
            if not name_value:
                message, danger = "站点名称不能为空", True
            elif len(name_value) > 30:
                message, danger = "站点名称不能超过 30 字", True
            elif any(ch in name_value for ch in '"<>\r\n'):
                message, danger = "站点名称不能包含引号、尖括号或换行", True
            elif not score_raw.isdigit() or not (1 <= int(score_raw) <= 100):
                message, danger = "稿件满分须为 1-100 的整数", True
            else:
                new_score = int(score_raw)
                changes = []
                if name_value != old_name:
                    changes.append("站点名称「%s」→「%s」" % (old_name, name_value))
                if new_score != old_score:
                    changes.append("稿件满分 %d → %d" % (old_score, new_score))
                try:
                    with transaction.atomic():
                        siteconfig.set_site_values({
                            "name": name_value, "score_total": str(new_score)
                        })
                        if changes:
                            syslog.log_event(
                                actor=request.user, category="site",
                                action="site.update",
                                summary="保存站点信息：%s" % "、".join(changes),
                                target_type="site", target_label="站点信息",
                                detail={
                                    "name_before": old_name,
                                    "name_after": name_value,
                                    "score_before": old_score,
                                    "score_after": new_score,
                                },
                            )
                except Exception:  # noqa: BLE001
                    logging.getLogger("oa.site").exception("站点配置保存失败")
                    message, danger = "写入站点配置失败，请稍后重试或联系管理员。", True
                else:
                    message = "站点信息已保存，全站即时生效。"
                    score_value = new_score

    bg_kind, bg_detail = siteconfig.login_bg_kind()
    return render(
        request,
        "users/site.html",
        {
            "name_value": name_value,
            "score_value": score_value,
            "logo_value": siteconfig.site_logo(),
            "bg_kind": bg_kind,
            "bg_detail": bg_detail,
            "bg_css": siteconfig.login_bg_css(),
            "site_theme": themes.site_default(),
            "site_theme_spec": themes.theme(themes.site_default()),
            "theme_options": themes.options(),
            "presets": [
                {"key": key, "label": label, "css": css}
                for key, (label, css) in siteconfig.PRESET_BACKGROUNDS.items()
            ],
            "active_tab": active_tab,
            "signing": extension_signing.status(extension_signing.default_gecko_id()),
            "message": message,
            "danger": danger,
        },
    )
