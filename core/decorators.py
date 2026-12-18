"""权限工具：视图内权限软拦截 `require_perm`。

登录校验统一使用 Django 原生 `login_required`；页面级 403 由
`require_perm(..., raise_exception=True)` 抛 `PermissionDenied`，
列表内操作使用 `?denied=` 重定向提示。
"""

from __future__ import annotations

import logging

from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

from core import rbac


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
