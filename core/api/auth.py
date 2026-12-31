"""API 令牌：签发、哈希、校验与端点装饰器。

为什么不用全局中间件：鉴权只对 `/api/` 有意义，做成装饰器可以精确标注每个
端点所需的 scope，也不会给网页端请求增加一次 token 查询。审计日志同样在
装饰器里统一记录（含失败与 404），满足契约「每次请求记一笔」的要求。

凭据查找与 scope 有效集计算已收口到 ``core.api.credentials``（HANDOVER/44）；
本模块只保留签发校验（``create_token``）与端点装饰器（``api_endpoint``），
兼容导出 ``hash_token/new_token/parse_scopes`` 供已有调用方使用。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from functools import wraps

from django.http import Http404, HttpResponse
from django.views.decorators.csrf import csrf_exempt

from core.api import ALL_SCOPES
from core.api.cors import extension_cors_origin, private_network_allowed
from core.api.credentials import (
    TOKEN_BYTES,
    TOKEN_PREFIX,
    TOUCH_INTERVAL,
    Credential,
    authenticate,
    hash_token,
    new_token,
    parse_scopes,
)
from core.api.http import ApiForbidden, ApiParamError, fail
from core.api.policy import DataScope, normalize_data_scope
from core.login_throttle import client_ip as _client_ip
from core.ratelimit import allow as _rate_allow
from core.ratelimit import setting_limit as _rate_limit

logger = logging.getLogger("oa.api")


def scope_error(scopes) -> str:
    """返回错误文案；空串表示全部合法。"""
    unknown = [s for s in scopes if s not in ALL_SCOPES]
    if unknown:
        return "未知 scope：%s（可用：%s）" % ("、".join(unknown), "、".join(ALL_SCOPES))
    if not scopes:
        return "至少需要一个 scope"
    return ""


def create_token(name: str, scopes, expires_at: datetime | None = None,
                 data_scope=None, created_by: int | None = None,
                 kind: str = "service", user_id: int | None = None) -> tuple[str, object]:
    """签发令牌，返回 `(明文, ApiToken)`；明文只应展示这一次。

    kind=service 时按 data_scope 固定行级范围；kind=pat 时绑定 user_id，
    data_scope 留空（鉴权时按用户当前组权限实时推导）。
    """
    from core.models import ApiToken

    if kind not in (ApiToken.KIND_SERVICE, ApiToken.KIND_PAT):
        raise ValueError("未知令牌类型：%s" % kind)
    cleaned = parse_scopes(",".join(scopes) if not isinstance(scopes, str) else scopes)
    error = scope_error(cleaned)
    if error:
        raise ValueError(error)
    raw = new_token()
    token = ApiToken.objects.create(
        name=(name or "").strip()[:50] or "未命名",
        token_hash=hash_token(raw),
        kind=kind,
        user_id=user_id if kind == ApiToken.KIND_PAT else None,
        scopes=",".join(cleaned),
        data_scope=(
            {} if kind == ApiToken.KIND_PAT else normalize_data_scope(data_scope)
        ),
        created_by_id=created_by,
        created_at=datetime.now(),
        expires_at=expires_at,
    )
    return raw, token


def _bearer(request) -> str:
    header = request.META.get("HTTP_AUTHORIZATION") or ""
    parts = header.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


# 兼容旧导入名（曾作为 OAuth 凭据专用视图对象）
OAuthCredential = Credential


def _extension_cors_origin(request) -> str:
    """兼容旧调用名：扩展 origin 白名单判定收口到 core.api.cors。"""
    return extension_cors_origin(request)


def api_endpoint(*required_scopes: str, methods: tuple[str, ...] = ("GET",)):
    """端点装饰器：方法/鉴权/scope/异常信封/审计一次收口。

    scope 校验统一交给 ``Credential.authorize``：服务令牌按声明，PAT/OAuth 按
    「令牌声明 ∩ 用户当前网页权限」，OAuth 再叠加「客户端当前允许 scope」。
    装饰器同时把所需 scope 挂到函数属性上，供授权目录契约测试扫描。

    Bearer API 由扩展侧边栏直接 fetch；扩展若因安装包主机权限未授予
    而走 CORS，仍需通过预检且能读取响应。这里仅对扩展 origin 放行，
    不向普通网页开放；鉴权仍由 Authorization 令牌负责。
    """

    def decorator(view):
        # API 只认 Bearer token，不依赖 Cookie/Session；浏览器扩展的
        # moz-extension:// / chrome-extension:// origin 无法预登记为可信来源，
        # 因此 API 视图统一豁免 Django CSRF。不要把该装饰器用于 Cookie 鉴权页面。
        @csrf_exempt
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            started = time.perf_counter()
            cors_origin = _extension_cors_origin(request)
            if request.method == "OPTIONS" and cors_origin:
                response = HttpResponse(status=204)
                response["Access-Control-Allow-Origin"] = cors_origin
                response["Access-Control-Allow-Methods"] = ", ".join(methods + ("OPTIONS",))
                response["Access-Control-Allow-Headers"] = "Authorization, Content-Type, Accept"
                response["Access-Control-Max-Age"] = "600"
                if private_network_allowed(request):
                    response["Access-Control-Allow-Private-Network"] = "true"
                response["Vary"] = "Origin"
                response["Cache-Control"] = "no-store"
                return response
            credential = None
            retry_after = 0
            if request.method not in methods:
                response = fail(
                    "method_not_allowed",
                    "仅支持 %s" % "/".join(methods),
                    405,
                )
            else:
                ip = _client_ip(request)
                ip_ok, retry_after = _rate_allow(
                    "api-ip:" + ip,
                    limit=_rate_limit("API_IP_RATE_LIMIT_PER_MINUTE", 600),
                )
                if not ip_ok:
                    response = fail("rate_limited", "请求过于频繁，请稍后重试", 429)
                else:
                    credential = authenticate(_bearer(request))
                    if credential is None:
                        # 不记录令牌内容，只记录头部是否到达 WSGI；Apache 未开
                        # WSGIPassAuthorization 时这里会是 False，避免只看到 401 盲查。
                        logger.info(
                            "api unauthorized %s %s has_authorization=%s",
                            request.method, request.path,
                            bool(request.META.get("HTTP_AUTHORIZATION")),
                        )
                        message = "缺少或无效的 API token"
                        if not request.META.get("HTTP_AUTHORIZATION"):
                            message += "（服务端未收到 Authorization 头）"
                        response = fail("unauthorized", message, 401)
                        response["WWW-Authenticate"] = 'Bearer realm="oa"'
                    elif not credential.authorize(required_scopes):
                        response = fail(
                            "forbidden",
                            "token 缺少所需 scope：%s" % "、".join(sorted(required_scopes)),
                            403,
                        )
                    else:
                        token_identity = "%s:%s" % (
                            credential.kind, credential.id or credential.label
                        )
                        token_ok, retry_after = _rate_allow(
                            "api-token:" + token_identity,
                            limit=_rate_limit("API_RATE_LIMIT_PER_MINUTE", 300),
                        )
                        if not token_ok:
                            response = fail(
                                "rate_limited", "请求过于频繁，请稍后重试", 429
                            )
                        else:
                            request.api_token = credential
                            request.api_credential = credential
                            request.api_user = credential.actor_user
                            credential.touch()
                            try:
                                request.api_scope = DataScope.for_credential(credential)
                                response = view(request, *args, **kwargs)
                            except ApiForbidden as exc:
                                response = fail("forbidden", str(exc), 403)
                            except ApiParamError as exc:
                                response = fail("invalid_param", str(exc), 400)
                            except Http404:
                                response = fail("not_found", "资源不存在或不可见", 404)
                            except Exception:  # noqa: BLE001 —— 对外只给错误码，堆栈只进日志
                                logger.exception(
                                    "api 未处理异常 %s %s", request.method, request.path
                                )
                                response = fail("internal_error", "服务内部错误", 500)

            if retry_after:
                response["Retry-After"] = str(retry_after)
            elapsed_ms = (time.perf_counter() - started) * 1000
            subject = credential.actor_user if credential is not None else None
            logger.info(
                "api %s %s -> %s token=%s%s %.0fms",
                request.method,
                request.get_full_path()[:160],
                getattr(response, "status_code", "?"),
                getattr(credential, "label", "-") if credential is not None else "-",
                (" user=%s" % subject.username) if subject is not None else "",
                elapsed_ms,
            )
            response["Cache-Control"] = "no-store"
            response["X-Content-Type-Options"] = "nosniff"
            if cors_origin:
                response["Access-Control-Allow-Origin"] = cors_origin
                response["Vary"] = "Origin"
            return response

        wrapper.required_scopes = tuple(required_scopes)
        wrapper.api_methods = tuple(methods)
        return wrapper

    return decorator
