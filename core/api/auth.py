"""API 令牌：签发、哈希、校验与端点装饰器。

为什么不用全局中间件：鉴权只对 `/api/` 有意义，做成装饰器可以精确标注每个
端点所需的 scope，也不会给网页端请求增加一次 token 查询。审计日志同样在
装饰器里统一记录（含失败与 404），满足契约「每次请求记一笔」的要求。
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
from datetime import datetime, timedelta
from functools import wraps

from django.http import Http404, HttpResponse
from django.views.decorators.csrf import csrf_exempt

from core.api import ALL_SCOPES
from core.api.http import ApiForbidden, ApiParamError, fail
from core.api.policy import DataScope, normalize_data_scope
from core.api.scopes import allowed_scopes_for

logger = logging.getLogger("oa.api")

TOKEN_PREFIX = "oa_"
TOKEN_BYTES = 32
# 每次请求都写 last_used_at 会让只读接口变成写接口；按分钟粒度节流即可
TOUCH_INTERVAL = timedelta(seconds=60)


def hash_token(raw: str) -> str:
    """库里只存 SHA-256 哈希；令牌本身不含业务信息。"""
    return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)


def parse_scopes(raw: str | None) -> list[str]:
    seen: list[str] = []
    for chunk in (raw or "").replace(" ", "").split(","):
        if chunk and chunk not in seen:
            seen.append(chunk)
    return seen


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


class OAuthCredential:
    """OAuth access token 的鉴权视图对象：与 ApiToken 一样供装饰器/DataScope 使用。"""

    kind = "oauth"

    def __init__(self, row):
        self._row = row
        self.id = row.id
        self.scopes = row.scopes
        self.user = row.user
        self.name = "oauth:%s" % (
            getattr(getattr(row, "client", None), "name", "") or "client"
        )
        self.last_used_at = row.last_used_at

    @property
    def pk(self):
        return self._row.pk

    def touch(self) -> None:
        now = datetime.now()
        if self.last_used_at and now - self.last_used_at < TOUCH_INTERVAL:
            return
        try:
            from core.models import OAuthToken

            OAuthToken.objects.filter(pk=self._row.pk).update(last_used_at=now)
            self.last_used_at = now
            self._row.last_used_at = now
        except Exception:  # noqa: BLE001 —— 用量统计失败不该让业务请求失败
            logger.warning("oauth token last_used_at 更新失败 id=%s", getattr(self, "id", "?"))


def authenticate(raw: str):
    """按哈希查令牌并校验吊销/到期/绑定账号；无效一律返回 None（不区分原因）。

    支持服务令牌（ApiToken.kind=service）、个人令牌（pat）与 OAuth access token。
    """
    from core.models import ApiToken, OAuthToken

    if not raw:
        return None
    digest = hash_token(raw)
    token = ApiToken.objects.select_related("user").filter(token_hash=digest).first()
    if token is not None:
        if token.revoked:
            return None
        if token.expires_at and token.expires_at <= datetime.now():
            return None
        if token.kind == ApiToken.KIND_PAT:
            # 个人令牌绑定用户：账号删除或停用后立即失效。
            if token.user is None or not token.user.is_active:
                return None
        return token
    row = (
        OAuthToken.objects.select_related("user", "client")
        .filter(access_hash=digest)
        .first()
    )
    if row is None or row.revoked:
        return None
    if row.access_expires_at <= datetime.now():
        return None
    if row.client is None or not row.client.enabled:
        return None
    if row.user is None or not row.user.is_active:
        return None
    return OAuthCredential(row)


def _touch(token) -> None:
    """惰性更新 last_used_at（最多一分钟一次），失败不阻断请求。"""
    if hasattr(token, "touch"):
        token.touch()
        return
    now = datetime.now()
    if token.last_used_at and now - token.last_used_at < TOUCH_INTERVAL:
        return
    try:
        from core.models import ApiToken

        ApiToken.objects.filter(pk=token.pk).update(last_used_at=now)
        token.last_used_at = now
    except Exception:  # noqa: BLE001 —— 用量统计失败不该让业务请求失败
        logger.warning("api token last_used_at 更新失败 id=%s", getattr(token, "pk", "?"))


def _extension_cors_origin(request) -> str:
    """只对浏览器扩展自带的 origin 放行 CORS，网页 origin 不在这里开放。"""
    origin = request.headers.get("Origin", "")
    if origin.startswith(("chrome-extension://", "moz-extension://")):
        return origin
    return ""


def api_endpoint(*required_scopes: str, methods: tuple[str, ...] = ("GET",)):
    """端点装饰器：方法/鉴权/scope/异常信封/审计一次收口。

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
                if request.headers.get("Access-Control-Request-Private-Network") == "true":
                    response["Access-Control-Allow-Private-Network"] = "true"
                response["Vary"] = "Origin"
                response["Cache-Control"] = "no-store"
                return response
            token = None
            subject = None
            if request.method not in methods:
                response = fail(
                    "method_not_allowed",
                    "仅支持 %s" % "/".join(methods),
                    405,
                )
            else:
                token = authenticate(_bearer(request))
                if token is None:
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
                else:
                    effective_scopes = parse_scopes(token.scopes)
                    if getattr(token, "kind", "service") in ("pat", "oauth"):
                        subject = token.user
                        # 个人令牌 / OAuth 令牌的 scope 上限按用户当前网页权限实时取交集。
                        allowed = set(allowed_scopes_for(subject))
                        effective_scopes = [
                            scope for scope in effective_scopes if scope in allowed
                        ]
                    if set(required_scopes) - set(effective_scopes):
                        response = fail(
                            "forbidden",
                            "token 缺少所需 scope：%s" % "、".join(sorted(required_scopes)),
                            403,
                        )
                    else:
                        request.api_token = token
                        request.api_user = subject
                        _touch(token)
                        try:
                            request.api_scope = DataScope.from_token(
                                token, user=subject, scopes=effective_scopes
                            )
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

            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "api %s %s -> %s token=%s%s %.0fms",
                request.method,
                request.get_full_path()[:160],
                getattr(response, "status_code", "?"),
                getattr(token, "name", "-") if token is not None else "-",
                (" user=%s" % subject.username) if subject is not None else "",
                elapsed_ms,
            )
            response["Cache-Control"] = "no-store"
            response["X-Content-Type-Options"] = "nosniff"
            if cors_origin:
                response["Access-Control-Allow-Origin"] = cors_origin
                response["Vary"] = "Origin"
            return response

        return wrapper

    return decorator
