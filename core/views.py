"""核心视图：登录/登出、首页跳转、健康检查、旧浏览器承接页。"""

from __future__ import annotations

from django.contrib.auth import authenticate as django_authenticate
from django.contrib.auth import login as django_login
from django.contrib.auth import logout as django_logout
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from core.context_processors import landing_url
from core.forms import LoginForm
from core.login_throttle import (
    clear_failures,
    client_ip,
    lock_seconds_left,
    login_attempt_limits,
    record_failure,
    throttle_key,
)
from core.siteconfig import site_name


def login_view(request):
    """登录：兼容旧库 bcrypt / 遗留 MD5，成功后写入 Django 原生会话键。"""
    if getattr(request.user, "is_authenticated", False):
        return redirect(landing_url(request.user))

    error = ""
    username = ""
    if request.method == "POST":
        login_form = LoginForm(request.POST)
        if login_form.is_valid():
            username = login_form.cleaned_data.get("username", "")
            password = login_form.cleaned_data.get("password", "")
        else:
            password = ""
        # 失败限流落库：用户名+IP 组合、用户名、IP 三维度同时计数。
        ip = client_ip(request)
        limits = login_attempt_limits(username, ip)
        remaining = max((lock_seconds_left(key) for key, _limit in limits), default=0)
        if remaining > 0:
            error = "尝试次数过多，请 %d 秒后再试" % remaining
        else:
            user = django_authenticate(request, username=username, password=password)
            if user is None:
                left = None
                for key, limit in limits:
                    result = record_failure(key, max_fails=limit)
                    if key != limits[-1][0]:
                        left = result if left is None else min(left, result)
                if any(lock_seconds_left(key) > 0 for key, _limit in limits):
                    left = 0
                if left is None or left <= 0:
                    error = "尝试次数过多，请 5 分钟后再试"
                else:
                    error = "用户名或密码不正确（还可尝试 %d 次）" % left
            else:
                clear_failures(*(key for key, _limit in limits))
                django_login(request, user, backend="core.auth_backend.OAUserBackend")
                nxt = (
                    (login_form.cleaned_data.get("next", "")
                     if login_form.is_valid() else "")
                    or request.GET.get("next") or landing_url(user)
                )
                if not nxt or not url_has_allowed_host_and_scheme(
                    nxt, {request.get_host()}, require_https=request.is_secure()
                ):
                    nxt = landing_url(user)
                return redirect(nxt)

    return render(
        request,
        "core/login.html",
        {"error": error, "username": username, "next": request.GET.get("next", "")},
    )


def logout_view(request):
    # 登出必须走 POST + CSRF，避免被第三方页面用 GET 图片/链接强制踢下线。
    if request.method != "POST":
        return redirect("login")
    django_logout(request)
    return redirect("login")


def brand_403(request, exception=None):
    """统一 403：权限不足（handler403）。页面说明原因并给返回入口。"""
    return render(request, "403.html", status=403)


def brand_404(request, exception=None):
    """统一 404（DEBUG=False 时由 handler404 调用；页面与站点风格一致）。"""
    return render(request, "404.html", status=404)


def brand_500(request):
    """统一 500：不暴露异常细节，只给可操作提示。"""
    return render(request, "500.html", status=500)


@login_required
def home(request):
    """首页进入当前账号首个可见导航页（无 docs.view 时不再固定跳稿件库 403）。"""
    return redirect(landing_url(request.user))


def health(request):
    """运维健康检查（供 Apache / 监控探活；不暴露敏感信息）。"""
    db_ok = False
    try:
        connection.ensure_connection()
        db_ok = connection.is_usable()
    except Exception:  # noqa: BLE001 —— 健康检查必须兜底，不能抛 500
        db_ok = False
    return JsonResponse(
        {
            "ok": db_ok,
            "app": "oa-v2",
            "site": site_name(),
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
