"""OAuth 2.0 最小服务实现：设备授权码（RFC 8628）+ 授权码 + PKCE（S256）。

设计要点：
- 令牌与授权码一律只存 SHA-256 哈希；access/refresh 使用不透明随机串，不做 JWT；
- 用户同意时按「客户端允许 scope ∩ 用户当前网页权限」取交集，请求时再与用户
  当前身份组权限及客户端当前允许 scope 实时取交集（与 PAT 共用 `allowed_scopes_for`）；
- refresh 每次轮换并作废旧值；检测到旧 refresh 复用即吊销整条 family；
- 客户端登记默认公开客户端（PKCE/设备码），机密客户端额外校验 secret；
- 客户端登记/变更/启停/密钥轮换、同意与令牌签发/刷新/撤销写系统日志（category=api），
  只记元数据，不落明文密钥/令牌。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

from django.conf import settings
from django.db import transaction

from core.api.auth import hash_token, parse_scopes
from core.api.scopes import ALL_SCOPES, allowed_scopes_for

ACCESS_PREFIX = "oa_at_"
REFRESH_PREFIX = "oa_rt_"
CODE_PREFIX = "oa_ac_"
DEVICE_PREFIX = "oa_dc_"
SECRET_PREFIX = "oa_cs_"

ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)
CODE_TTL = timedelta(minutes=5)
DEVICE_TTL = timedelta(minutes=10)
DEVICE_INTERVAL = 5
DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
USER_CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXYZ23456789"
CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{3,64}$")


class OAuthError(Exception):
    """RFC 6749 错误；视图层转成 {"error","error_description"}。"""

    def __init__(self, error: str, description: str = "", status: int = 400):
        super().__init__(description or error)
        self.error = error
        self.description = description or error
        self.status = status


def scope_text(scopes) -> str:
    return " ".join(scopes or ())


def parse_scope_text(raw) -> list[str]:
    """OAuth 参数 scope 以空格分隔（也兼容逗号）；未知 scope 抛 invalid_scope。"""
    chunks = []
    for part in str(raw or "").replace(",", " ").split():
        if part and part not in chunks:
            chunks.append(part)
    unknown = [item for item in chunks if item not in ALL_SCOPES]
    if unknown:
        raise OAuthError("invalid_scope", "未知 scope：%s" % "、".join(unknown), 400)
    return [item for item in ALL_SCOPES if item in chunks]


def _client_scopes(client) -> list[str]:
    return parse_scopes(client.allowed_scopes)


def _effective(client, requested, user=None) -> list[str]:
    wanted = set(requested or ())
    allowed = set(_client_scopes(client))
    if user is not None:
        allowed &= set(allowed_scopes_for(user))
    return [item for item in ALL_SCOPES if item in wanted and item in allowed]


effective_scopes = _effective


def _now() -> datetime:
    return datetime.now()


def _audit(action: str, summary: str, *, actor=None, target=None,
           target_type: str = "oauth_client", target_id=None,
           target_label: str = "", detail: dict | None = None) -> None:
    """写系统日志：只记元数据，绝不落客户端密钥/授权码/令牌明文。"""
    from core import syslog

    if target is not None:
        if target_id is None:
            target_id = getattr(target, "id", None)
        if not target_label:
            target_label = getattr(target, "client_id", "") or getattr(target, "name", "")
    syslog.log_event(
        actor=actor,
        category="api",
        action=action[:32],
        summary=(summary or "")[:255],
        target_type=target_type[:32],
        target_id=target_id,
        target_label=(target_label or "")[:128],
        detail=detail if isinstance(detail, dict) else {},
    )


def _clean_client_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise ValueError("请填写应用名称")
    if len(cleaned) > 80:
        raise ValueError("应用名称不能超过 80 字")
    return cleaned


def _clean_client_scopes(allowed_scopes) -> list[str]:
    if isinstance(allowed_scopes, str):
        scopes = parse_scope_text(allowed_scopes)
    else:
        scopes = parse_scope_text(" ".join(allowed_scopes or []))
    if not scopes:
        raise ValueError("至少需要一个允许的 scope")
    return scopes


def normalize_redirect_uris(redirect_uris) -> list[str]:
    """校验并去重回调地址：仅允许 http/https 完整 URL，拒绝空白、片段与认证信息。"""
    if isinstance(redirect_uris, str):
        raw_items = redirect_uris.replace("\r", "\n").splitlines()
    else:
        raw_items = list(redirect_uris or [])
    clean: list[str] = []
    for raw in raw_items:
        uri = str(raw or "").strip()
        if not uri:
            continue
        if len(uri) > 500:
            raise ValueError("回调地址不能超过 500 字符")
        if any(ch.isspace() for ch in uri) or "#" in uri:
            raise ValueError("回调地址不能包含空白或片段：%s" % uri)
        parts = urlsplit(uri)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("回调地址必须是 http/https 完整 URL：%s" % uri)
        if parts.username or parts.password:
            raise ValueError("回调地址不能包含认证信息：%s" % uri)
        host = (parts.hostname or "").strip().lower()
        if (
            getattr(settings, "REQUIRE_HTTPS_REDIRECT_URI", False)
            and parts.scheme == "http"
            and host not in ("localhost", "127.0.0.1", "::1")
        ):
            raise ValueError("HTTPS 部署下回调地址必须使用 https（本机回环除外）：%s" % uri)
        if uri not in clean:
            clean.append(uri)
    if len(clean) > 20:
        raise ValueError("回调地址最多 20 个")
    return clean


# ---------------------------------------------------------------- 客户端
def create_client(name: str, allowed_scopes, redirect_uris=None, is_public: bool = True,
                  client_id: str = "", actor_id=None, actor=None):
    """登记 OAuth 客户端，返回 `(明文 secret 或 '', OAuthClient)`。"""
    from core.models import OAuthClient

    cleaned_name = _clean_client_name(name)
    scopes = _clean_client_scopes(allowed_scopes)
    clean_redirects = normalize_redirect_uris(redirect_uris)
    cid = (client_id or "").strip() or ("oa-" + secrets.token_hex(6))
    if not CLIENT_ID_RE.match(cid):
        raise ValueError("client_id 只能包含字母、数字、点、下划线与连字符，长度 3-64")
    if OAuthClient.objects.filter(client_id=cid).exists():
        raise ValueError("client_id 已存在")
    raw_secret = ""
    secret_hash = ""
    if not is_public:
        raw_secret = SECRET_PREFIX + secrets.token_urlsafe(24)
        secret_hash = hash_token(raw_secret)
    client = OAuthClient.objects.create(
        client_id=cid,
        name=cleaned_name,
        secret_hash=secret_hash,
        is_public=bool(is_public),
        redirect_uris=clean_redirects,
        allowed_scopes=",".join(scopes),
        enabled=True,
        created_by_id=actor_id if actor_id is not None else getattr(actor, "id", None),
        created_at=_now(),
    )
    _audit(
        "oauth.client.create",
        "登记 OAuth 应用「%s」" % cleaned_name,
        actor=actor,
        target=client,
        detail={
            "client_id": cid,
            "is_public": bool(is_public),
            "allowed_scopes": scopes,
            "redirect_uri_count": len(clean_redirects),
        },
    )
    return raw_secret, client


def update_client(client, name: str, allowed_scopes, redirect_uris=None, actor=None):
    """编辑应用名称、允许 scope 与回调地址；收窄 scope 对既有 access token 立即生效。"""
    cleaned_name = _clean_client_name(name)
    scopes = _clean_client_scopes(allowed_scopes)
    clean_redirects = normalize_redirect_uris(redirect_uris)
    before = parse_scopes(client.allowed_scopes)
    client.name = cleaned_name
    client.allowed_scopes = ",".join(scopes)
    client.redirect_uris = clean_redirects
    client.save(update_fields=["name", "allowed_scopes", "redirect_uris", "updated_at"])
    _audit(
        "oauth.client.update",
        "更新 OAuth 应用「%s」" % cleaned_name,
        actor=actor,
        target=client,
        detail={
            "client_id": client.client_id,
            "allowed_scopes_before": before,
            "allowed_scopes_after": scopes,
            "redirect_uri_count": len(clean_redirects),
        },
    )
    return client


def set_client_enabled(client, enabled: bool, actor=None) -> int:
    """启用/停用客户端；停用时立即吊销其全部令牌（重新启用也不会复活旧令牌）。"""
    from core.models import OAuthToken

    enabled = bool(enabled)
    revoked = 0
    with transaction.atomic():
        client.enabled = enabled
        client.save(update_fields=["enabled", "updated_at"])
        if not enabled:
            revoked = OAuthToken.objects.filter(client=client, revoked=False).update(
                revoked=True
            )
    _audit(
        "oauth.client.enable" if enabled else "oauth.client.disable",
        "%s OAuth 应用「%s」" % ("启用" if enabled else "停用", client.name),
        actor=actor,
        target=client,
        detail={
            "client_id": client.client_id,
            "enabled": enabled,
            "revoked_tokens": revoked,
        },
    )
    return revoked


def rotate_client_secret(client, actor=None):
    """为机密客户端生成新密钥并作废旧密钥；返回 `(明文, client)`，明文只展示一次。"""
    if client.is_public:
        raise ValueError("公开客户端不使用密钥")
    raw = SECRET_PREFIX + secrets.token_urlsafe(24)
    client.secret_hash = hash_token(raw)
    client.save(update_fields=["secret_hash", "updated_at"])
    _audit(
        "oauth.client.rotate_secret",
        "轮换 OAuth 应用「%s」的密钥" % client.name,
        actor=actor,
        target=client,
        detail={"client_id": client.client_id},
    )
    return raw, client


def revoke_client_tokens(client, actor=None) -> int:
    """吊销某应用的全部访问/刷新令牌（不撤销用户同意记录）。"""
    from core.models import OAuthToken

    count = OAuthToken.objects.filter(client=client, revoked=False).update(revoked=True)
    _audit(
        "oauth.token.revoke_all",
        "吊销应用「%s」的全部令牌（%d 条）" % (client.name, count),
        actor=actor,
        target=client,
        detail={"client_id": client.client_id, "revoked_tokens": count},
    )
    return count


def revoke_client_grants(client, actor=None) -> int:
    """撤销某应用的全部用户授权并吊销其令牌。"""
    from core.models import OAuthGrant, OAuthToken

    now = _now()
    with transaction.atomic():
        grants = OAuthGrant.objects.filter(client=client, revoked_at__isnull=True)
        count = grants.update(revoked_at=now)
        revoked = OAuthToken.objects.filter(client=client, revoked=False).update(
            revoked=True
        )
    _audit(
        "oauth.grant.revoke_all",
        "撤销应用「%s」的全部授权（%d 条）" % (client.name, count),
        actor=actor,
        target=client,
        detail={
            "client_id": client.client_id,
            "revoked_grants": count,
            "revoked_tokens": revoked,
        },
    )
    return count


def get_client(client_id: str):
    from core.models import OAuthClient

    cid = (client_id or "").strip()
    client = OAuthClient.objects.filter(client_id=cid, enabled=True).first() if cid else None
    if client is None:
        raise OAuthError("invalid_client", "客户端不存在或已停用", 401)
    return client


def verify_client(client_id: str, client_secret: str = ""):
    client = get_client(client_id)
    if not client.is_public:
        secret = (client_secret or "").strip()
        if not secret or not client.secret_hash or not hmac.compare_digest(
            client.secret_hash, hash_token(secret)
        ):
            raise OAuthError("invalid_client", "客户端密钥无效", 401)
    return client


# ---------------------------------------------------------------- 令牌签发/刷新/吊销
def _new_pair(client, user, scopes: list[str], family_id: str | None = None,
              action: str = "oauth.token.issue"):
    from core.models import OAuthToken

    now = _now()
    raw_access = ACCESS_PREFIX + secrets.token_urlsafe(32)
    raw_refresh = REFRESH_PREFIX + secrets.token_urlsafe(32)
    row = OAuthToken.objects.create(
        access_hash=hash_token(raw_access),
        refresh_hash=hash_token(raw_refresh),
        family_id=family_id or uuid4().hex,
        client=client,
        user=user,
        scopes=",".join(scopes),
        access_expires_at=now + ACCESS_TTL,
        refresh_expires_at=now + REFRESH_TTL,
        created_at=now,
    )
    payload = {
        "access_token": raw_access,
        "token_type": "Bearer",
        "expires_in": int(ACCESS_TTL.total_seconds()),
        "refresh_token": raw_refresh,
        "scope": scope_text(scopes),
    }
    _audit(
        action,
        "%s OAuth 令牌（应用「%s」）"
        % ("刷新" if action == "oauth.token.refresh" else "签发", client.name),
        actor=user,
        target=client,
        detail={
            "client_id": client.client_id,
            "scopes": list(scopes),
            "token_id": row.id,
        },
    )
    return payload, row


def _require_active_user(user):
    if user is None or not getattr(user, "is_active", False):
        raise OAuthError("invalid_grant", "账号不存在或已停用", 400)


def exchange_code(client_id: str, code: str, redirect_uri: str, code_verifier: str,
                  client_secret: str = ""):
    """授权码 + PKCE 换取令牌。"""
    from core.models import OAuthCode

    client = verify_client(client_id, client_secret)
    raw_code = (code or "").strip()
    verifier = (code_verifier or "").strip()
    if not raw_code or not verifier:
        raise OAuthError("invalid_request", "缺少 code 或 code_verifier", 400)
    if len(verifier) < 43 or len(verifier) > 128 or not re.match(r"^[A-Za-z0-9._~-]+$", verifier):
        raise OAuthError("invalid_grant", "code_verifier 长度或字符不符合 PKCE 要求", 400)
    row = OAuthCode.objects.select_related("client", "user").filter(
        code_hash=hash_token(raw_code)
    ).first()
    if row is None or row.client_id != client.id:
        raise OAuthError("invalid_grant", "授权码无效", 400)
    now = _now()
    if row.used_at is not None:
        raise OAuthError("invalid_grant", "授权码已使用", 400)
    if row.expires_at <= now:
        raise OAuthError("invalid_grant", "授权码已过期", 400)
    if row.redirect_uri and (redirect_uri or "").strip() != row.redirect_uri:
        raise OAuthError("invalid_grant", "redirect_uri 不匹配", 400)
    if row.code_challenge_method != "S256" or not row.code_challenge:
        raise OAuthError("invalid_grant", "缺少 PKCE 校验", 400)
    expected = pkce_challenge(verifier)
    if not hmac.compare_digest(row.code_challenge, expected):
        raise OAuthError("invalid_grant", "code_verifier 校验失败", 400)
    if row.client.enabled is False:
        raise OAuthError("invalid_client", "客户端不存在或已停用", 401)
    _require_active_user(row.user)
    scopes = _effective(client, parse_scopes(row.scopes), row.user)
    if not scopes:
        raise OAuthError("invalid_grant", "用户当前无权使用该应用的任何 scope", 400)
    with transaction.atomic():
        updated = OAuthCode.objects.filter(pk=row.pk, used_at__isnull=True).update(used_at=now)
        if not updated:
            raise OAuthError("invalid_grant", "授权码已使用", 400)
        payload, _new_row = _new_pair(client, row.user, scopes)
    ensure_grant(row.user, client, scopes)
    return payload


def refresh_tokens(client_id: str, refresh_token: str, client_secret: str = ""):
    """轮换 refresh：旧 refresh 立即失效；检测到旧 refresh 复用则吊销整条 family。"""
    from core.models import OAuthToken

    client = verify_client(client_id, client_secret)
    raw = (refresh_token or "").strip()
    if not raw:
        raise OAuthError("invalid_request", "缺少 refresh_token", 400)
    row = OAuthToken.objects.select_related("client", "user").filter(
        refresh_hash=hash_token(raw)
    ).first()
    if row is None or row.client_id != client.id:
        raise OAuthError("invalid_grant", "刷新令牌无效", 400)
    now = _now()
    if row.refresh_rotated_at is not None:
        # 已轮换的旧 refresh 被再次使用：视为泄露，吊销整条 family。
        OAuthToken.objects.filter(family_id=row.family_id).update(revoked=True)
        _audit(
            "oauth.token.reuse_revoked",
            "检测到刷新令牌复用，已吊销应用「%s」的一条授权" % client.name,
            actor=row.user,
            target=client,
            detail={
                "client_id": client.client_id,
                "family_id": row.family_id,
                "reason": "refresh_token_reuse",
            },
        )
        raise OAuthError("invalid_grant", "刷新令牌已失效，请重新授权", 400)
    if row.revoked or row.refresh_expires_at <= now:
        raise OAuthError("invalid_grant", "刷新令牌已失效，请重新授权", 400)
    _require_active_user(row.user)
    scopes = _effective(client, parse_scopes(row.scopes), row.user)
    if not scopes:
        raise OAuthError("invalid_grant", "用户当前无权使用该应用的任何 scope", 400)
    with transaction.atomic():
        updated = OAuthToken.objects.filter(
            pk=row.pk, revoked=False, refresh_rotated_at__isnull=True
        ).update(refresh_rotated_at=now, revoked=True)
        if not updated:
            OAuthToken.objects.filter(family_id=row.family_id).update(revoked=True)
            raise OAuthError("invalid_grant", "刷新令牌已失效，请重新授权", 400)
        payload, _new_row = _new_pair(
            client, row.user, scopes, family_id=row.family_id,
            action="oauth.token.refresh",
        )
    return payload


def revoke_token(client_id: str, token: str, client_secret: str = "",
                 token_type_hint: str = "") -> None:
    """RFC 7009：找不到或不属于该客户端也返回成功，避免探测。"""
    from core.models import OAuthToken

    try:
        client = verify_client(client_id, client_secret)
    except OAuthError:
        return
    raw = (token or "").strip()
    if not raw:
        return
    digest = hash_token(raw)
    row = OAuthToken.objects.filter(access_hash=digest).first()
    by_refresh = False
    if row is None:
        row = OAuthToken.objects.filter(refresh_hash=digest).first()
        by_refresh = row is not None
    if row is None or row.client_id != client.id:
        return
    if by_refresh:
        OAuthToken.objects.filter(family_id=row.family_id).update(revoked=True)
    else:
        OAuthToken.objects.filter(pk=row.pk).update(revoked=True)
    _audit(
        "oauth.token.revoke",
        "撤销应用「%s」的一个令牌" % client.name,
        actor=row.user,
        target=client,
        detail={
            "client_id": client.client_id,
            "token_id": row.id,
            "by_refresh": by_refresh,
        },
    )


# ---------------------------------------------------------------- 授权码与同意
def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256((verifier or "").encode("ascii", "ignore")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def create_code(client, user, scopes, redirect_uri: str, code_challenge: str,
                code_challenge_method: str = "S256") -> str:
    from core.models import OAuthCode

    if code_challenge_method != "S256":
        raise OAuthError("invalid_request", "仅支持 code_challenge_method=S256", 400)
    challenge = (code_challenge or "").strip()
    if not challenge or len(challenge) > 128:
        raise OAuthError("invalid_request", "缺少或非法的 code_challenge", 400)
    now = _now()
    raw = CODE_PREFIX + secrets.token_urlsafe(32)
    OAuthCode.objects.create(
        code_hash=hash_token(raw),
        client=client,
        user=user,
        scopes=",".join(scopes),
        redirect_uri=redirect_uri,
        code_challenge=challenge,
        code_challenge_method="S256",
        expires_at=now + CODE_TTL,
        created_at=now,
    )
    return raw


def ensure_grant(user, client, scopes) -> None:
    from core.models import OAuthGrant

    now = _now()
    scope_text_value = ",".join(scopes)
    grant, created = OAuthGrant.objects.get_or_create(
        user=user, client=client,
        defaults={"scopes": scope_text_value, "created_at": now},
    )
    changed = created or grant.revoked_at is not None or grant.scopes != scope_text_value
    if not created:
        grant.scopes = scope_text_value
        grant.revoked_at = None
        grant.save(update_fields=["scopes", "revoked_at", "updated_at"])
    if changed:
        _audit(
            "oauth.grant.approve",
            "用户「%s」授权应用「%s」" % (user.username, client.name),
            actor=user,
            target=client,
            detail={
                "client_id": client.client_id,
                "user": user.username,
                "scopes": list(scopes),
            },
        )


def _normalize_user_code(raw: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]", "", raw or "").upper()
    if len(text) != 8:
        return (raw or "").strip().upper()
    return text[:4] + "-" + text[4:]


def _new_user_code() -> str:
    from core.models import OAuthDeviceCode

    for _ in range(10):
        chunk = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(8))
        code = chunk[:4] + "-" + chunk[4:]
        if not OAuthDeviceCode.objects.filter(user_code=code).exists():
            return code
    raise OAuthError("server_error", "无法生成设备码", 500)


# ---------------------------------------------------------------- 设备授权码（RFC 8628）
def start_device(client_id: str, scope_raw: str = "") -> dict:
    from core.models import OAuthDeviceCode

    client = get_client(client_id)
    if not client.is_public:
        raise OAuthError("unauthorized_client", "设备码流程仅对公开客户端开放", 400)
    requested = parse_scope_text(scope_raw) if str(scope_raw or "").strip() else _client_scopes(client)
    if not requested or set(requested) - set(_client_scopes(client)):
        raise OAuthError("invalid_scope", "请求的 scope 超出该客户端允许范围", 400)
    now = _now()
    raw_device = DEVICE_PREFIX + secrets.token_urlsafe(32)
    user_code = _new_user_code()
    OAuthDeviceCode.objects.create(
        device_code_hash=hash_token(raw_device),
        user_code=user_code,
        client=client,
        scopes=",".join(requested),
        status="pending",
        expires_at=now + DEVICE_TTL,
        interval_seconds=DEVICE_INTERVAL,
        created_at=now,
    )
    return {
        "device_code": raw_device,
        "user_code": user_code,
        "expires_in": int(DEVICE_TTL.total_seconds()),
        "interval": DEVICE_INTERVAL,
    }


def preview_device(user_code: str):
    """设备授权页展示用：返回仍未过期且待确认的设备码记录。"""
    from core.models import OAuthDeviceCode

    code = _normalize_user_code(user_code)
    if not code:
        return None
    return OAuthDeviceCode.objects.select_related("client").filter(
        user_code=code, status="pending", expires_at__gt=_now()
    ).first()


def approve_device(user, user_code: str, allow: bool = True):
    from core.models import OAuthDeviceCode

    row = preview_device(user_code)
    if row is None:
        raise OAuthError("expired_token", "授权码不存在或已过期，请在扩展中重新发起授权", 400)
    if not allow:
        row.status = "denied"
        row.save(update_fields=["status", "updated_at"])
        return row
    scopes = _effective(row.client, parse_scopes(row.scopes), user)
    if not scopes:
        raise OAuthError("invalid_scope", "当前账号没有可用于该应用的权限", 400)
    ensure_grant(user, row.client, scopes)
    row.status = "approved"
    row.user = user
    row.granted_scopes = ",".join(scopes)
    row.save(update_fields=["status", "user", "granted_scopes", "updated_at"])
    return row


def poll_device(client_id: str, device_code: str, client_secret: str = ""):
    from core.models import OAuthDeviceCode

    client = verify_client(client_id, client_secret)
    raw = (device_code or "").strip()
    if not raw:
        raise OAuthError("invalid_request", "缺少 device_code", 400)
    row = OAuthDeviceCode.objects.select_related("client", "user").filter(
        device_code_hash=hash_token(raw)
    ).first()
    if row is None or row.client_id != client.id:
        raise OAuthError("invalid_grant", "device_code 无效", 400)
    now = _now()
    if row.status == "pending":
        if row.expires_at <= now:
            raise OAuthError("expired_token", "设备码已过期，请重新发起授权", 400)
        raise OAuthError("authorization_pending", "等待用户在 OA 页面确认授权", 400)
    if row.status == "denied":
        raise OAuthError("access_denied", "用户已拒绝授权", 400)
    if row.status == "consumed":
        raise OAuthError("invalid_grant", "device_code 已使用", 400)
    if row.expires_at <= now:
        raise OAuthError("expired_token", "设备码已过期，请重新发起授权", 400)
    _require_active_user(row.user)
    scopes = _effective(client, parse_scopes(row.granted_scopes or row.scopes), row.user)
    if not scopes:
        raise OAuthError("invalid_grant", "用户当前无权使用该应用的任何 scope", 400)
    with transaction.atomic():
        updated = OAuthDeviceCode.objects.filter(
            pk=row.pk, status="approved"
        ).update(status="consumed")
        if not updated:
            raise OAuthError("invalid_grant", "device_code 已使用", 400)
        payload, _new_row = _new_pair(client, row.user, scopes)
    ensure_grant(row.user, client, scopes)
    return payload


# ---------------------------------------------------------------- 用户已授权应用
def user_grants(user):
    from core.models import OAuthGrant

    return (
        OAuthGrant.objects.filter(user=user)
        .select_related("client")
        .order_by("-id")
    )


def _revoke_grant_row(grant, actor=None) -> int:
    from core.models import OAuthToken

    now = _now()
    with transaction.atomic():
        grant.revoked_at = now
        grant.save(update_fields=["revoked_at", "updated_at"])
        revoked = OAuthToken.objects.filter(
            user=grant.user, client=grant.client, revoked=False
        ).update(revoked=True)
    _audit(
        "oauth.grant.revoke",
        "撤销用户「%s」对应用「%s」的授权" % (grant.user.username, grant.client.name),
        actor=actor,
        target=grant.client,
        detail={
            "client_id": grant.client.client_id,
            "user": grant.user.username,
            "revoked_tokens": revoked,
        },
    )
    return revoked


def revoke_user_grant(user, grant_id) -> None:
    from core.models import OAuthGrant

    try:
        pk = int(grant_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("授权记录不存在") from exc
    grant = OAuthGrant.objects.select_related("client", "user").filter(
        pk=pk, user=user
    ).first()
    if grant is None:
        raise ValueError("授权记录不存在")
    _revoke_grant_row(grant, actor=user)


def admin_revoke_grant(grant_id, actor=None) -> int:
    """管理员撤销任意一条用户授权，并吊销对应令牌。"""
    from core.models import OAuthGrant

    try:
        pk = int(grant_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("授权记录不存在") from exc
    grant = OAuthGrant.objects.select_related("client", "user").filter(pk=pk).first()
    if grant is None:
        raise ValueError("授权记录不存在")
    return _revoke_grant_row(grant, actor=actor)


def revoke_token_row(token_row, actor=None) -> None:
    """管理员吊销单个 OAuth 令牌（访问令牌与同 family 刷新令牌一并失效）。"""
    from core.models import OAuthToken

    if token_row is None:
        raise ValueError("令牌不存在")
    with transaction.atomic():
        OAuthToken.objects.filter(family_id=token_row.family_id).update(revoked=True)
    _audit(
        "oauth.token.revoke",
        "管理员吊销应用「%s」的一个令牌" % (token_row.client.name or "client"),
        actor=actor,
        target=token_row.client,
        detail={
            "client_id": token_row.client.client_id,
            "token_id": token_row.id,
            "user": getattr(token_row.user, "username", ""),
        },
    )
