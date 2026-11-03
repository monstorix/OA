"""管理中心：用户管理与站点设置（仅管理员）。"""

from __future__ import annotations

from urllib.parse import urlencode

from django.db import transaction
from django.db.models import Count
from django.urls import reverse
from django.shortcuts import redirect, render

from core import rbac, siteconfig, themes
from core.auth import hash_password
from core.decorators import require_perm, role_required
from core.sysinfo import environment
from core.models import (
    Doc,
    DocEditLock,
    DocReporter,
    DocformTpl,
    OAUser,
    Rundown,
    RundownTpl,
    Tag,
)
from core.siteconfig import score_total, site_name
from core.common import PAGE_SIZE, clamp_page, page_slice, password_error, total_pages_of, username_error

ROLE_TAG = {"admin": "theme-danger", "editor": "theme-info", "reporter": "theme-success"}

def _groups() -> list[dict]:
    """可选身份组（来自 /roles/ 的配置）。"""
    config = rbac.load_config()
    order = ["admin", "editor", "reporter"]
    keys = sorted(config["groups"], key=lambda k: (order.index(k) if k in order else 99, k))
    return [{"key": k, "label": config["groups"][k]["label"]} for k in keys]

def _group_label(key: str) -> str:
    return rbac.load_config()["groups"].get(key, {}).get("label", key)

def _has_roles_perm(group_key: str) -> bool:
    perms = rbac.load_config()["groups"].get(group_key, {}).get("perms", set())
    return "roles.manage" in perms

def _admin_count(exclude_uid: int = 0) -> int:
    """还有几个账号能管权限（用于“至少保留一名”守卫）。"""
    count = 0
    for user in OAUser.objects.all():
        if user.id == exclude_uid:
            continue
        if _has_roles_perm(rbac.group_key_for(user)):
            count += 1
    return count

def _write_legacy_urole(uid: int, group: str) -> None:
    """共存期把组同步回旧站能读的 urole；列被删后自动跳过。"""
    rbac.set_legacy_urole(uid, group)

def _admin_guard(request, perm: str = "users.manage"):
    """管理员页面的统一入口：不再判断中文角色，改看权限。"""
    return require_perm(request, perm)

@role_required()
def manage_home(request):
    """管理概览：状态摘要 + 内容资源 / 系统管理分组入口。"""
    denied = _admin_guard(request, "sysinfo.view")
    if denied:
        return denied
    return render(
        request,
        "core/manage.html",
        {
            "doc_count": Doc.objects.count(),
            "pending_count": Doc.objects.filter(status=0).count(),
            "user_count": OAUser.objects.count(),
            "tag_count": Tag.objects.count(),
            "rundown_count": Rundown.objects.count(),
            "rundown_tpl_count": RundownTpl.objects.count(),
            "docform_tpl_count": DocformTpl.objects.count(),
            "env": environment(),
        },
    )

@role_required()
def user_list(request):
    denied = _admin_guard(request)
    if denied:
        return denied
    kw = (request.GET.get("kw") or "").strip()
    queryset = OAUser.objects.all()
    if kw:
        queryset = queryset.filter(username__icontains=kw)
    total = queryset.count()
    total_pages = total_pages_of(total, PAGE_SIZE)
    page = clamp_page(request.GET.get("page"), total_pages)
    users = page_slice(queryset.order_by("id"), page, PAGE_SIZE)

    doc_counts = {}
    if users:
        for row in (
            Doc.objects.filter(Reporter__in=[u.id for u in users])
            .values("Reporter")
            .annotate(cnt=Count("id"))
        ):
            doc_counts[row["Reporter"]] = row["cnt"]

    messages = {
        "created": "用户已创建。",
        "saved": "用户资料已保存。",
        "deleted": "用户已删除。",
        "missing": "用户不存在。",
        "inuse": "该用户仍关联稿件（主记者或合作记者），请先在稿件中改派后再删除。",
        "self": "不能删除当前登录账号。",
        "lastadmin": "至少保留一名管理员，不能删除最后一名管理员。",
    }
    base = "?" + urlencode({"kw": kw}) + "&page=" if kw else "?page="
    rows = [
        {
            "id": u.id,
            "username": u.username or "",
            "group_key": rbac.group_key_for(u),
            "group_label": _group_label(u.role),
            "role_class": ROLE_TAG.get(u.role, "theme-secondary"),
            "doc_count": doc_counts.get(u.id, 0),
            "is_self": u.id == request.user.id,
        }
        for u in users
    ]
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
            "message": messages.get((request.GET.get("msg") or "").strip(), ""),
            "self_id": request.user.id,
        },
    )

@role_required()
def user_new(request):
    denied = _admin_guard(request)
    if denied:
        return denied
    error = ""
    groups = _groups()
    form = {"username": "", "group": "reporter", "password": "", "password2": ""}
    if request.method == "POST":
        form = {
            "username": (request.POST.get("username") or "").strip(),
            "group": (request.POST.get("group") or "reporter").strip(),
            "password": request.POST.get("password") or "",
            "password2": request.POST.get("password2") or "",
        }
        if form["group"] not in {g["key"] for g in groups}:
            error = "身份组无效"
        else:
            error = username_error(form["username"]) or password_error(
                form["password"], form["password2"]
            )
        if not error and OAUser.objects.filter(username=form["username"]).exists():
            error = "该用户名已存在，请换一个"
        if not error:
            user = OAUser.objects.create(
                username=form["username"],
                password=hash_password(form["password"].strip()),
            )
            rbac.set_user_group(user.id, form["group"])
            rbac.set_legacy_urole(user.id, form["group"])
            return redirect(reverse("user_list") + "?msg=created")
    return render(
        request,
        "users/form.html",
        {"error": error, "form": form, "groups": groups, "target": None, "is_self": False},
    )

@role_required()
def user_edit(request, uid: int):
    denied = _admin_guard(request)
    if denied:
        return denied
    target = OAUser.objects.filter(pk=uid).first()
    if target is None:
        return redirect(reverse("user_list") + "?msg=missing")
    error = ""
    groups = _groups()
    current_group = target.role
    form = {
        "username": target.username or "",
        "group": current_group,
        "password": "",
        "password2": "",
    }
    is_self = target.id == request.user.id
    if request.method == "POST":
        form = {
            "username": (request.POST.get("username") or "").strip(),
            "group": (request.POST.get("group") or current_group).strip(),
            "password": request.POST.get("password") or "",
            "password2": request.POST.get("password2") or "",
        }
        if form["group"] not in {g["key"] for g in groups}:
            error = "身份组无效"
        elif is_self and not _has_roles_perm(form["group"]):
            error = "不能把自己的账号改成没有「权限设置」权限的组（会失去管理能力）"
        else:
            error = username_error(form["username"])
            if not error and form["password"].strip():
                error = password_error(form["password"], form["password2"])
            if not error and OAUser.objects.filter(username=form["username"]).exclude(pk=target.id).exists():
                error = "该用户名已被其他用户占用"
            if (
                not error
                and _has_roles_perm(current_group)
                and not _has_roles_perm(form["group"])
                and _admin_count(exclude_uid=target.id) <= 0
            ):
                error = "至少保留一名能管理权限的账号"
        if not error:
            values = {"username": form["username"]}
            if form["password"].strip():
                values["password"] = hash_password(form["password"].strip())
            OAUser.objects.filter(pk=target.id).update(**values)
            rbac.set_user_group(target.id, form["group"])
            _write_legacy_urole(target.id, form["group"])
            if is_self:
                request.session["uname"] = form["username"]
            return redirect(reverse("user_list") + "?msg=saved")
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

@role_required()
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
    if _has_roles_perm(rbac.group_key_for(target)) and _admin_count(exclude_uid=target.id) <= 0:
        return redirect(reverse("user_list") + "?msg=lastadmin")
    doc_count = Doc.objects.filter(Reporter=target.id).count()
    bind_count = DocReporter.objects.filter(user_id=target.id).count()
    if doc_count or bind_count:
        return redirect(reverse("user_list") + "?msg=inuse")
    with transaction.atomic():
        DocEditLock.objects.filter(user_id=target.id).delete()
        OAUser.objects.filter(pk=target.id).delete()
    return redirect(reverse("user_list") + "?msg=deleted")

@role_required()
def site_settings(request):
    denied = _admin_guard(request, "site.manage")
    if denied:
        return denied
    message = ""
    danger = False
    name_value = site_name()
    score_value = score_total()

    if request.method == "POST":
        action = (request.POST.get("action") or "info").strip()
        if action == "logo":
            url, err = siteconfig.save_brand_image(
                request.FILES.get("logo"), "logo", allow_svg=True
            )
            if err:
                message, danger = err, True
            else:
                old = siteconfig.site_logo()
                siteconfig.set_site_values({"logo": url})
                siteconfig.drop_brand_image(old)
                message = "站点 Logo 已更新。"
        elif action == "logo_clear":
            old = siteconfig.site_logo()
            siteconfig.set_site_values({"logo": ""})
            siteconfig.drop_brand_image(old)
            message = "已恢复默认站点图标。"
        elif action == "bg_preset":
            preset = (request.POST.get("preset") or "").strip()
            if preset not in siteconfig.PRESET_BACKGROUNDS:
                message, danger = "预设背景无效", True
            else:
                old = siteconfig.login_bg_value()
                siteconfig.set_site_values({"login_bg": "preset:" + preset})
                siteconfig.drop_brand_image(old)
                message = "登录页背景已更新。"
        elif action == "bg_upload":
            url, err = siteconfig.save_brand_image(request.FILES.get("login_bg"), "login-bg")
            if err:
                message, danger = err, True
            else:
                old = siteconfig.login_bg_value()
                siteconfig.set_site_values({"login_bg": url})
                siteconfig.drop_brand_image(old)
                message = "登录页背景已更新。"
        elif action == "bg_clear":
            old = siteconfig.login_bg_value()
            siteconfig.set_site_values({"login_bg": ""})
            siteconfig.drop_brand_image(old)
            message = "已恢复默认背景。"
        elif action == "theme":
            key = (request.POST.get("theme") or "").strip()
            if not themes.valid(key):
                message, danger = "配色主题无效", True
            else:
                siteconfig.set_site_values({"theme": key})
                message = "站点配色已更新为「%s」。" % themes.theme(key)["label"]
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
                message, danger = "稿件总分须为 1-100 的整数", True
            else:
                try:
                    siteconfig.set_site_values({
                        "name": name_value, "score_total": str(int(score_raw))
                    })
                except Exception as exc:  # noqa: BLE001
                    message, danger = f"写入站点配置失败：{exc}", True
                else:
                    message = "站点信息已保存，全站即时生效。"
                    score_value = int(score_raw)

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
            "message": message,
            "danger": danger,
        },
    )
