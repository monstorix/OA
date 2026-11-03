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


def keepalive(request):
    """会话保活探针（兼容旧站 js/DocEdit.js 的相对路径 keepalive.asp）。

    旧站靠 ASP 会话闲置计时；新栈是签名 Cookie，会话有效与否即 uid 能否解析。
    为保持「浏览器开着就会话不断」的行为，命中时标记会话已修改，
    由会话中间件重发 Cookie、顺延过期时间（SESSION_COOKIE_AGE）。
    返回 {"ok": bool}，绝不重定向；响应禁止任何层级缓存
    （旧站曾因缓存了 {"ok":false} 导致过期横幅常驻、保存被误拦）。
    """
    authed = bool(getattr(request.user, "is_authenticated", False))
    if authed:
        request.session.modified = True
    response = JsonResponse({"ok": authed})
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


def legacy_page(request):
    """旧浏览器承接页：仅提示，不做跳转（避免旧站那种回跳循环）。"""
    from core.legacy import force_url

    return render(request, "core/legacy.html", {"force_url": force_url(request)}, status=200)


def not_found(request, exception=None):
    """全局 404：品牌化页面（替代 Django 默认页）。"""
    return render(request, "404.html", status=404)
