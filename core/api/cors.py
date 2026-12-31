"""浏览器扩展 CORS 白名单与 Private-Network 许可判定。

扩展安装后的 origin 由浏览器生成（Firefox 每次安装还可能不同），因此默认
放行 `chrome-extension://` / `moz-extension://` 协议；生产如需收敛到固定
扩展实例，设置 `OA_EXTENSION_CORS_ORIGINS`（逗号分隔）后只允许精确匹配。
`Access-Control-Allow-Private-Network` 默认关闭，仅在明确配置时放行。
"""

from __future__ import annotations

from django.conf import settings

_EXTENSION_SCHEMES = ("chrome-extension://", "moz-extension://")


def extension_cors_origin(request) -> str:
    origin = (request.headers.get("Origin") or "").strip()
    if not origin:
        return ""
    allowed = getattr(settings, "EXTENSION_CORS_ORIGINS", None) or []
    if allowed:
        return origin if origin in allowed else ""
    if origin.startswith(_EXTENSION_SCHEMES):
        return origin
    return ""


def private_network_allowed(request) -> bool:
    """只有显式开启且请求声明 Private-Network 时才回许可头。"""
    if not bool(getattr(settings, "API_ALLOW_PRIVATE_NETWORK", False)):
        return False
    return request.headers.get("Access-Control-Request-Private-Network") == "true"
