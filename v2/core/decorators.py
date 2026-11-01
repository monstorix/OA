"""权限装饰器：登录校验与角色校验（等价旧站的 79 处重复守卫）。"""

from __future__ import annotations

from functools import wraps
from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponseForbidden
from django.shortcuts import redirect


def role_required(*roles: str):
    """要求已登录；给定 roles 时还要求角色命中（jz/bj/admin）。"""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not getattr(user, "is_authenticated", False):
                target = f"{settings.LOGIN_URL}?next={quote(request.get_full_path())}"
                return redirect(target)
            if roles and getattr(user, "role", "") not in roles:
                return HttpResponseForbidden("权限不足：当前角色无权访问该页面。")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
