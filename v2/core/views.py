"""核心视图：登录/登出、首页占位、健康检查。"""

from __future__ import annotations

from django.db import connection
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from core.auth import authenticate
from core.decorators import role_required
from core.models import Doc, OAUser, Rundown, RundownItem, Tag
from core.siteconfig import site_name


def login_view(request):
    """登录：兼容旧库 bcrypt / 遗留 MD5，成功后写入签名 Cookie 会话。"""
    if getattr(request.user, "is_authenticated", False):
        return redirect("home")

    error = ""
    username = ""
    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(username, password)
        if user is None:
            error = "用户名或密码不正确"
        else:
            request.session.flush()
            request.session["uid"] = user.id
            request.session["uname"] = user.username or ""
            request.session["role"] = user.role
            nxt = request.POST.get("next") or request.GET.get("next") or ""
            if not nxt or not url_has_allowed_host_and_scheme(
                nxt, {request.get_host()}, require_https=request.is_secure()
            ):
                nxt = "/"
            return redirect(nxt)

    return render(
        request,
        "core/login.html",
        {"error": error, "username": username, "next": request.GET.get("next", "")},
    )


def logout_view(request):
    request.session.flush()
    return redirect("login")


@role_required()
def home(request):
    """首页占位：用真实计数验证旧库连通与模型映射正确。"""
    stats = [
        ("稿件", Doc.objects.count()),
        ("用户", OAUser.objects.count()),
        ("标签", Tag.objects.count()),
        ("串联单", Rundown.objects.count()),
        ("串联单条目", RundownItem.objects.count()),
    ]
    return render(request, "core/home.html", {"stats": stats})


def health(request):
    """运维健康检查（供 nginx / 监控探活；不暴露敏感信息）。"""
    db_ok = False
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            db_ok = cur.fetchone()[0] == 1
    except Exception:  # noqa: BLE001 —— 健康检查必须兜底，不能抛 500
        db_ok = False
    return JsonResponse(
        {
            "ok": db_ok,
            "app": "oa-v2",
            "site": site_name(),
            "db": connection.settings_dict.get("NAME"),
        },
        json_dumps_params={"ensure_ascii": False},
    )
