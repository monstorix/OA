"""核心视图：登录/登出、首页跳转、健康检查、旧浏览器承接页。"""

from __future__ import annotations

from django.db import connection
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from core.auth import authenticate
from core.decorators import role_required
from core.siteconfig import site_name


def login_view(request):
    """登录：兼容旧库 bcrypt / 遗留 MD5，成功后写入签名 Cookie 会话。"""
    if getattr(request.user, "is_authenticated", False):
        return redirect("docs_list")

    error = ""
    username = ""
    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        # 失败限速：同一会话连续 5 次失败后锁 5 分钟，挡住脚本化的口令猜测。
        # 注意：会话存在签名 Cookie 里，清 Cookie 可绕过——真正的分布式限速应放
        # 数据库或缓存；这里先挡住最常见的暴力尝试，不引入新依赖。
        import time as _time

        now = _time.time()
        locked_until = float(request.session.get("login_locked_until") or 0)
        if locked_until > now:
            error = "尝试次数过多，请 %d 秒后再试" % int(locked_until - now)
            user = None
            locked = True
        else:
            locked = False
            user = authenticate(username, password)
        if locked:
            pass
        elif user is None:
            fails = int(request.session.get("login_fails") or 0) + 1
            if fails >= 5:
                request.session["login_locked_until"] = now + 300
                request.session["login_fails"] = 0
                error = "尝试次数过多，请 5 分钟后再试"
            else:
                request.session["login_fails"] = fails
                error = "用户名或密码不正确（还可尝试 %d 次）" % (5 - fails)
        else:
            request.session.flush()
            request.session["uid"] = user.id
            request.session["uname"] = user.username or ""
            request.session["role"] = user.role
            nxt = request.POST.get("next") or request.GET.get("next") or "/docs/"
            if not nxt or not url_has_allowed_host_and_scheme(
                nxt, {request.get_host()}, require_https=request.is_secure()
            ):
                nxt = "/docs/"
            return redirect(nxt)

    return render(
        request,
        "core/login.html",
        {"error": error, "username": username, "next": request.GET.get("next", "")},
    )


def logout_view(request):
    request.session.flush()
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


@role_required()
def home(request):
    """首页直接进稿件库（沿用旧站 Bulma 的习惯，不再做“基础状态”占位页）。"""
    return redirect("docs_list")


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
