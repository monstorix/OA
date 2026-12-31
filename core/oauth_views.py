"""OAuth 2.0 端点与授权页：设备码（扩展）、授权码+PKCE（Web/桌面）、令牌与撤销。

`/oauth/token`、`/oauth/device_authorization`、`/oauth/revoke` 为无 Cookie API，
统一豁免 CSRF 并对扩展 origin 放行 CORS；`/oauth/authorize`、`/oauth/device` 与
「已授权应用」是网页会话页，保留 CSRF 与登录校验。
"""

from __future__ import annotations

import json
import logging
from functools import wraps
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt

from core import oauth, rbac, scope as scope_service
from core.api.auth import parse_scopes
from core.api.cors import extension_cors_origin, private_network_allowed
from core.api.scopes import describe, label_for
from core.login_throttle import client_ip as _client_ip
from core.oauth import DEVICE_GRANT_TYPE, OAuthError
from core.ratelimit import allow as _rate_allow
from core.ratelimit import setting_limit as _rate_limit

logger = logging.getLogger("oa.api")
_EXT_ORIGINS = ("chrome-extension://", "moz-extension://")
_DEFAULT_JSON_BODY_LIMIT = 64 * 1024


def _cors_origin(request) -> str:
    """兼容旧调用名：扩展 origin 白名单判定收口到 core.api.cors。"""
    return extension_cors_origin(request)


def _oauth_error(error: str, description: str, status: int = 400) -> JsonResponse:
    response = JsonResponse(
        {"error": error, "error_description": description},
        status=status,
        json_dumps_params={"ensure_ascii": False},
    )
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def oauth_api_view(methods=("POST",)):
    """Bearer/表单 OAuth API 装饰器：CORS 预检、CSRF 豁免、错误信封与禁缓存。"""

    def decorator(view):
        @csrf_exempt
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            cors_origin = _cors_origin(request)
            if request.method == "OPTIONS":
                if not cors_origin:
                    return _oauth_error("invalid_request", "仅支持 %s" % "/".join(methods), 405)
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
            if request.method not in methods:
                response = _oauth_error(
                    "invalid_request", "仅支持 %s" % "/".join(methods), 405
                )
            else:
                ok, retry_after = _rate_allow(
                    "oauth-ip:" + _client_ip(request),
                    limit=_rate_limit("OAUTH_RATE_LIMIT_PER_MINUTE", 240),
                )
                if not ok:
                    response = _oauth_error(
                        "temporarily_unavailable", "请求过于频繁，请稍后重试", 429
                    )
                    response["Retry-After"] = str(retry_after)
                else:
                    try:
                        response = view(request, *args, **kwargs)
                    except OAuthError as exc:
                        response = _oauth_error(exc.error, exc.description, exc.status)
                    except Exception:  # noqa: BLE001 —— OAuth 端点只返回错误码，堆栈进日志
                        logger.exception("oauth 未处理异常 %s %s", request.method, request.path)
                        response = _oauth_error("server_error", "服务内部错误", 500)
            if cors_origin:
                response["Access-Control-Allow-Origin"] = cors_origin
                response["Vary"] = "Origin"
            response["Cache-Control"] = "no-store"
            response["X-Content-Type-Options"] = "nosniff"
            return response

        return wrapper

    return decorator


def _param(request, key: str) -> str:
    if key in request.POST:
        return (request.POST.get(key) or "").strip()
    if (request.content_type or "").split(";")[0].strip() == "application/json":
        try:
            limit = int(getattr(settings, "OAUTH_JSON_BODY_LIMIT", _DEFAULT_JSON_BODY_LIMIT))
        except (TypeError, ValueError):
            limit = _DEFAULT_JSON_BODY_LIMIT
        limit = max(1024, limit)
        raw_length = request.META.get("CONTENT_LENGTH")
        if raw_length:
            try:
                if int(raw_length) > limit:
                    raise OAuthError("invalid_request", "请求体过大", 413)
            except ValueError:
                pass
        raw = request.body
        if len(raw) > limit:
            raise OAuthError("invalid_request", "请求体过大", 413)
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            data = {}
        if isinstance(data, dict):
            return str(data.get(key) or "").strip()
    return ""


# ---------------------------------------------------------------- 无 Cookie OAuth API
@oauth_api_view(("POST",))
def device_authorization(request):
    payload = oauth.start_device(_param(request, "client_id"), _param(request, "scope"))
    payload["verification_uri"] = request.build_absolute_uri(reverse("oauth_device"))
    return JsonResponse(payload)


@oauth_api_view(("POST",))
def token_endpoint(request):
    grant_type = _param(request, "grant_type")
    client_id = _param(request, "client_id")
    client_secret = _param(request, "client_secret")
    if grant_type == "authorization_code":
        payload = oauth.exchange_code(
            client_id, _param(request, "code"), _param(request, "redirect_uri"),
            _param(request, "code_verifier"), client_secret,
        )
    elif grant_type == "refresh_token":
        payload = oauth.refresh_tokens(
            client_id, _param(request, "refresh_token"), client_secret
        )
    elif grant_type == DEVICE_GRANT_TYPE:
        payload = oauth.poll_device(
            client_id, _param(request, "device_code"), client_secret
        )
    else:
        raise OAuthError("unsupported_grant_type", "不支持的 grant_type", 400)
    return JsonResponse(payload)


@oauth_api_view(("POST",))
def revoke_endpoint(request):
    oauth.revoke_token(
        _param(request, "client_id"),
        _param(request, "token"),
        _param(request, "client_secret"),
        _param(request, "token_type_hint"),
    )
    return JsonResponse({})


# ---------------------------------------------------------------- 网页授权页（会话 + CSRF）
def _redirect_with(url: str, params: dict) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    for key, value in params.items():
        if value is not None and value != "":
            query[key] = value
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _authorize_params(request) -> dict:
    source = request.POST if request.method == "POST" else request.GET
    keys = (
        "response_type", "client_id", "redirect_uri", "scope", "state",
        "code_challenge", "code_challenge_method",
    )
    return {key: (source.get(key) or "").strip() for key in keys}


def _scope_items(scopes) -> list[dict]:
    return [
        {"key": key, "label": label_for(key), "description": describe(key)}
        for key in scopes
    ]


def _range_summary(user) -> str:
    parts = ["稿件范围：" + scope_service.title_of(scope_service.scope_of(user))]
    parts.append(
        "节目单：" + ("全部" if rbac.has_perm(user, "rundown.use") else "不可见")
    )
    return "；".join(parts)


def _redirect_trust(redirect_uri: str) -> dict:
    """授权完成后跳转目标的展示信息：只展示协议+主机+路径，不展示 query。"""
    parts = urlsplit(redirect_uri or "")
    host = parts.hostname or ""
    origin = "%s://%s" % (parts.scheme, parts.netloc) if parts.scheme and parts.netloc else ""
    path = parts.path or "/"
    return {
        "origin": origin,
        "host": host,
        "path": path,
        "display": origin + (path if path != "/" else ""),
    }


@login_required
def authorize(request):
    """授权码 + PKCE 同意页；确认后重定向回客户端回调地址。"""
    params = _authorize_params(request)
    try:
        if params["response_type"] != "code":
            raise OAuthError("unsupported_response_type", "仅支持 response_type=code", 400)
        client = oauth.get_client(params["client_id"])
        redirect_uri = params["redirect_uri"]
        if not redirect_uri or redirect_uri not in (client.redirect_uris or []):
            raise OAuthError("invalid_request", "redirect_uri 未登记或与登记值不匹配", 400)
        requested = oauth.parse_scope_text(params["scope"])
        if not requested:
            raise OAuthError("invalid_scope", "缺少 scope", 400)
        allowed = set(oauth.parse_scope_text(client.allowed_scopes))
        if set(requested) - allowed:
            raise OAuthError("invalid_scope", "请求的 scope 超出该客户端允许范围", 400)
        if params["code_challenge_method"] != "S256" or not params["code_challenge"]:
            raise OAuthError("invalid_request", "仅支持 PKCE（code_challenge_method=S256）", 400)
        effective = oauth.effective_scopes(client, requested, request.user)
        if not effective:
            raise OAuthError("access_denied", "当前账号没有可用于该应用的权限", 400)
    except OAuthError as exc:
        return render(request, "oauth/authorize.html", {
            "error": exc.description, "client": None, "scope_items": [],
            "params": params,
        }, status=exc.status)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "deny":
            return redirect(_redirect_with(redirect_uri, {
                "error": "access_denied", "error_description": "用户拒绝授权",
                "state": params["state"],
            }))
        if action == "approve":
            code = oauth.create_code(
                client, request.user, effective, redirect_uri,
                params["code_challenge"], params["code_challenge_method"],
            )
            oauth.ensure_grant(request.user, client, effective)
            return redirect(_redirect_with(redirect_uri, {
                "code": code, "state": params["state"],
            }))
        return render(request, "oauth/authorize.html", {
            "error": "请求操作无效", "client": client, "scope_items": _scope_items(effective),
            "params": params, "redirect_trust": _redirect_trust(redirect_uri),
        }, status=400)

    return render(request, "oauth/authorize.html", {
        "error": "",
        "client": client,
        "scope_items": _scope_items(effective),
        "requested_items": _scope_items(requested),
        "range_summary": _range_summary(request.user),
        "redirect_trust": _redirect_trust(redirect_uri),
        "params": params,
    })


@login_required
def device(request):
    """设备授权确认页：用户输入/核对 user_code 并允许或拒绝。"""
    message = ""
    danger = False
    code = (request.POST.get("user_code") or request.GET.get("user_code") or "").strip()
    preview = None
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action not in ("approve", "deny"):
                raise OAuthError("invalid_request", "请选择允许或拒绝", 400)
            oauth.approve_device(request.user, code, allow=(action == "approve"))
        except OAuthError as exc:
            message, danger = exc.description, True
        else:
            if action == "approve":
                message = "已允许该应用访问，可返回浏览器扩展。"
            else:
                message = "已拒绝该应用的授权请求。"
            code = ""
    if code:
        preview = oauth.preview_device(code)
    requested_items: list[dict] = []
    scope_items: list[dict] = []
    scope_block_reason = ""
    if preview is not None:
        requested = parse_scopes(preview.scopes)
        requested_items = _scope_items(requested)
        effective = oauth.effective_scopes(preview.client, requested, request.user)
        scope_items = _scope_items(effective)
        if not effective:
            scope_block_reason = (
                "当前账号没有可用于该应用的接口权限，请联系管理员检查身份组的"
                "稿件查看/编辑或检索权限后再授权。"
            )
    return render(request, "oauth/device.html", {
        "message": message,
        "danger": danger,
        "user_code": code,
        "preview": preview,
        "requested_items": requested_items,
        "scope_items": scope_items,
        "scope_block_reason": scope_block_reason,
        "range_summary": _range_summary(request.user) if preview is not None else "",
    })


@login_required
def authorizations(request):
    """我的资料 · 已授权应用：查看并撤销 OAuth 授权。"""
    from core.api.http import fmt_datetime

    message = ""
    danger = False
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "revoke":
            try:
                oauth.revoke_user_grant(request.user, request.POST.get("id"))
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                return redirect(reverse("account_authorizations") + "?msg=revoked")
        else:
            message, danger = "请求操作无效。", True
    elif (request.GET.get("msg") or "") == "revoked":
        message = "已撤销该应用的授权，相关访问令牌与刷新令牌立即失效。"

    rows = []
    for grant in oauth.user_grants(request.user):
        rows.append({
            "id": grant.id,
            "client_name": grant.client.name,
            "client_id": grant.client.client_id,
            "scopes": oauth.scope_text(parse_scopes(grant.scopes)),
            "scope_labels": "、".join(
                label_for(item) for item in parse_scopes(grant.scopes)
            ) or "-",
            "created_text": fmt_datetime(grant.created_at) or "-",
            "updated_text": fmt_datetime(grant.updated_at) or "-",
            "revoked": grant.revoked_at is not None,
            "revoked_text": fmt_datetime(grant.revoked_at) or "",
        })
    return render(request, "account/authorizations.html", {
        "rows": rows,
        "message": message,
        "danger": danger,
    })
