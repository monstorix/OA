"""权限装饰器：登录校验 + 权限校验（v2 的授权单位是权限，不是角色）。"""

from __future__ import annotations

import logging
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

from core import rbac


def perm_required(*perms: str, anyof: bool = False):
    """要求已登录，且具备给定权限（默认全部满足；anyof=True 时任一即可）。"""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            owned = rbac.permissions_for(request.user)
            ok = any(p in owned for p in perms) if anyof else all(p in owned for p in perms)
            if perms and not ok:
                raise PermissionDenied("权限不足：%s" % ",".join(perms))
            return view(request, *args, **kwargs)

        return login_required(wrapper)

    return decorator


def require_perm(request, perm: str, denied_url: str = "/docs/?denied=area",
                 raise_exception: bool = False):
    """视图内的软拦截：有权限返回 None，否则返回拒绝响应。

    两种拒绝语义，按场景选：
    - raise_exception=True：抛 PermissionDenied → 品牌 403 页。适合**页面级**入口
      （管理页、设置页），语义准确；
    - 默认：重定向回列表并带 ?denied= 提示。适合**列表内操作**（审稿/删除/批量），
      用户有上下文、知道回哪。
    """
    if rbac.has_perm(request.user, perm):
        return None
    if raise_exception:
        logging.getLogger("oa.authz").info(
            "拒绝访问 perm=%s user=%s path=%s", perm,
            getattr(request.user, "id", "?"), request.get_full_path()[:120])
        raise PermissionDenied("权限不足：%s" % perm)
    return redirect(denied_url)


def role_required(*roles: str):
    """（保留）登录校验兼容别名，底层已委托给 Django `login_required`。

    新代码请用 `perm_required` / `require_perm`；传了 roles 时按组 key 兼容。
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if roles and getattr(request.user, "role", "") not in roles:
                raise PermissionDenied("权限不足：当前身份无权访问该页面")
            return view(request, *args, **kwargs)

        return login_required(wrapper)

    return decorator
