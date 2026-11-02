"""管理中心：用户管理与站点设置（仅管理员）。"""

from __future__ import annotations

from urllib.parse import urlencode

from django.db import transaction
from django.db.models import Count
from django.shortcuts import redirect, render

from core.auth import hash_password
from core.decorators import role_required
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
from core.siteconfig import score_total, site_name, update_site_values

ROLES = ["记者", "编辑", "管理员"]
PAGE_SIZE = 20
ROLE_TAG = {"记者": "is-success is-light", "编辑": "is-info is-light", "管理员": "is-danger is-light"}


def _to_int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _admin_guard(request):
    if request.user.role != "admin":
        return redirect("/docs/?denied=area")
    return None


def _username_error(name: str) -> str:
    if not name:
        return "用户名不能为空"
    if len(name) > 20:
        return "用户名不能超过 20 字"
    if any(ord(ch) < 32 for ch in name):
        return "用户名不能包含换行或控制字符"
    return ""


def _password_error(pass1: str, pass2: str) -> str:
    if len(pass1) < 6 or len(pass1) > 32:
        return "密码必须为 6-32 位"
    if pass1.strip() != pass2.strip():
        return "两次输入的密码不一致"
    return ""


@role_required()
def manage_home(request):
    """管理概览：状态摘要 + 内容资源 / 系统管理分组入口。"""
    denied = _admin_guard(request)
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
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, _to_int(request.GET.get("page"), 1))
    page = min(page, total_pages)
    users = list(queryset.order_by("id")[(page - 1) * PAGE_SIZE : page * PAGE_SIZE])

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
            "urole": u.urole or "记者",
            "role_class": ROLE_TAG.get(u.urole or "记者", "is-light"),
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
    form = {"username": "", "urole": "记者", "password": "", "password2": ""}
    if request.method == "POST":
        form = {
            "username": (request.POST.get("username") or "").strip(),
            "urole": (request.POST.get("urole") or "记者").strip(),
            "password": request.POST.get("password") or "",
            "password2": request.POST.get("password2") or "",
        }
        if form["urole"] not in ROLES:
            error = "用户身份无效"
        else:
            error = _username_error(form["username"]) or _password_error(
                form["password"], form["password2"]
            )
        if not error and OAUser.objects.filter(username=form["username"]).exists():
            error = "该用户名已存在，请换一个"
        if not error:
            OAUser.objects.create(
                urole=form["urole"],
                username=form["username"],
                password=hash_password(form["password"].strip()),
            )
            return redirect("/users/?msg=created")
    return render(
        request,
        "users/form.html",
        {"error": error, "form": form, "roles": ROLES, "target": None, "is_self": False},
    )


@role_required()
def user_edit(request, uid: int):
    denied = _admin_guard(request)
    if denied:
        return denied
    target = OAUser.objects.filter(pk=uid).first()
    if target is None:
        return redirect("/users/?msg=missing")
    error = ""
    form = {
        "username": target.username or "",
        "urole": target.urole or "记者",
        "password": "",
        "password2": "",
    }
    is_self = target.id == request.user.id
    if request.method == "POST":
        form = {
            "username": (request.POST.get("username") or "").strip(),
            "urole": (request.POST.get("urole") or target.urole or "记者").strip(),
            "password": request.POST.get("password") or "",
            "password2": request.POST.get("password2") or "",
        }
        if form["urole"] not in ROLES:
            error = "用户身份无效"
        elif is_self and form["urole"] != "管理员":
            error = "不能修改自己的管理员身份（避免失去管理能力）"
        else:
            error = _username_error(form["username"])
            if not error and form["password"].strip():
                error = _password_error(form["password"], form["password2"])
            if not error and OAUser.objects.filter(username=form["username"]).exclude(pk=target.id).exists():
                error = "该用户名已被其他用户占用"
            if (
                not error
                and target.urole == "管理员"
                and form["urole"] != "管理员"
                and OAUser.objects.filter(urole="管理员").count() <= 1
            ):
                error = "至少保留一名管理员"
        if not error:
            values = {"username": form["username"], "urole": form["urole"]}
            if form["password"].strip():
                values["password"] = hash_password(form["password"].strip())
            OAUser.objects.filter(pk=target.id).update(**values)
            if is_self:
                request.session["uname"] = form["username"]
            return redirect("/users/?msg=saved")
    return render(
        request,
        "users/form.html",
        {
            "error": error,
            "form": form,
            "roles": ROLES,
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
        return redirect("/users/")
    target = OAUser.objects.filter(pk=uid).first()
    if target is None:
        return redirect("/users/?msg=missing")
    if target.id == request.user.id:
        return redirect("/users/?msg=self")
    if target.urole == "管理员" and OAUser.objects.filter(urole="管理员").count() <= 1:
        return redirect("/users/?msg=lastadmin")
    doc_count = Doc.objects.filter(Reporter=target.id).count()
    bind_count = DocReporter.objects.filter(user_id=target.id).count()
    if doc_count or bind_count:
        return redirect("/users/?msg=inuse")
    with transaction.atomic():
        DocEditLock.objects.filter(user_id=target.id).delete()
        OAUser.objects.filter(pk=target.id).delete()
    return redirect("/users/?msg=deleted")


@role_required()
def site_settings(request):
    denied = _admin_guard(request)
    if denied:
        return denied
    message = ""
    danger = False
    name_value = site_name()
    score_value = score_total()
    if request.method == "POST":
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
                update_site_values(name_value, int(score_raw))
            except Exception as exc:  # noqa: BLE001
                message, danger = f"写入站点配置失败：{exc}", True
            else:
                message = "站点信息已保存，全站即时生效。"
                score_value = int(score_raw)
    return render(
        request,
        "users/site.html",
        {
            "name_value": name_value,
            "score_value": score_value,
            "message": message,
            "danger": danger,
        },
    )
