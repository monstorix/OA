"""权限装饰器：登录校验 + 权限校验（v2 的授权单位是权限，不是角色）。"""

from __future__ import annotations

from functools import wraps
from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from core import rbac


def perm_required(*perms: str, anyof: bool = False):
    """要求已登录，且具备给定权限（默认全部满足；anyof=True 时任一即可）。"""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not getattr(user, "is_authenticated", False):
                target = f"{settings.LOGIN_URL}?next={quote(request.get_full_path())}"
                return redirect(target)
            owned = rbac.permissions_for(user)
            ok = any(p in owned for p in perms) if anyof else all(p in owned for p in perms)
            if perms and not ok:
                return HttpResponseForbidden("权限不足：当前身份无权访问该页面。")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def require_perm(request, perm: str, denied_url: str = "/docs/?denied=area"):
    """视图内的软拦截：没权限就返回一个 redirect 响应，否则返回 None。"""
    if rbac.has_perm(request.user, perm):
        return None
    return redirect(denied_url)


def role_required(*roles: str):
    """（保留）旧的角色校验。新代码请用 `perm_required` / `require_perm`。

    旧调用都是 `@role_required()`（只校验登录），因此这里不再做角色分支；
    传了 roles 的调用按“组 key”兼容，便于过渡期改造。
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not getattr(user, "is_authenticated", False):
                target = f"{settings.LOGIN_URL}?next={quote(request.get_full_path())}"
                return redirect(target)
            if roles and getattr(user, "role", "") not in roles:
                return HttpResponseForbidden("权限不足：当前身份无权访问该页面。")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
