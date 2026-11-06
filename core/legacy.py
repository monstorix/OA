"""旧浏览器（IE / 旧 EdgeHTML）承接页判定。

旧站在 IIS 层做了「双重跳转」：新站发现 IE → 跳到通知页，通知页再把人送回新站。
v2 精简为**单次就地拦截**：命中旧内核时，直接在**原 URL** 渲染提示页
（HTTP 200，不跳转、不产生回跳循环），并留一个 `?force=1` 的出口，
避免把还来不及换浏览器的用户彻底挡死。
"""

from __future__ import annotations

from django.conf import settings

# Trident 内核（IE11 及以下）与旧 EdgeHTML；现代 Edge 的 UA 是 "Edg/"，不会命中。
LEGACY_TOKENS = ("MSIE ", "Trident/", "Edge/")

# 这些前缀不拦截：静态资源必须放行，否则提示页自身没有样式；
# 健康检查/保活也不拦，便于监控与探活；`/api/` 是机器调用，不能被换成 HTML 提示页。
ALLOW_PREFIXES = ("/static/", "/legacy/", "/healthz", "/keepalive", "/api/")


def is_legacy_ua(user_agent: str | None) -> bool:
    """UA 是否来自 IE / 旧 EdgeHTML。"""
    ua = user_agent or ""
    return any(token in ua for token in LEGACY_TOKENS)


def should_intercept(request) -> bool:
    """是否应当就地拦截并渲染承接页。"""
    if not getattr(settings, "LEGACY_BROWSER_GATE", True):
        return False
    if request.GET.get("force") == "1":
        return False
    path = request.path or "/"
    if path.startswith(ALLOW_PREFIXES):
        return False
    return is_legacy_ua(request.META.get("HTTP_USER_AGENT"))


def force_url(request) -> str:
    """当前地址 + force=1（承接页上的「仍要访问」）。"""
    full = request.get_full_path() or "/"
    separator = "&" if "?" in full else "?"
    return full + separator + "force=1"
