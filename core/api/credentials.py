"""统一凭据层：服务令牌 / 个人令牌（PAT）/ OAuth access token。

把「查表、吊销/到期/账号校验、scope 有效集计算、last_used_at 节流更新」
从装饰器与各模型分支收口到一处（HANDOVER/44）：

- 服务令牌（service）：scope = 令牌声明 ∩ 目录，行级范围用存储的静态 data_scope；
- PAT：scope = 令牌声明 ∩ 本人当前网页权限投影，行级范围按身份组实时推导；
- OAuth：scope = 令牌声明 ∩ 客户端当前允许值 ∩ 本人当前网页权限投影，
  管理员收窄客户端 allowlist 或停权后，既有 access token 下一次请求立即受限。
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime, timedelta

from core.api.scopes import allowed_scopes_for, is_known_scope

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


class Credential:
    """鉴权通过后的统一凭据视图，供装饰器、数据范围与日志使用。"""

    def __init__(
        self,
        *,
        kind: str,
        source,
        actor_user=None,
        declared_scopes=(),
        data_scope=None,
        client=None,
        label: str = "",
    ):
        self.kind = kind
        self.source = source
        self.actor_user = actor_user
        self.declared_scopes = tuple(declared_scopes)
        self.data_scope = data_scope
        self.client = client
        self.id = getattr(source, "id", None)
        self.pk = getattr(source, "pk", None)
        self.name = label or getattr(source, "name", "") or kind
        self.last_used_at = getattr(source, "last_used_at", None)

    @property
    def user(self):
        """兼容旧字段名：个人/OAuth 凭据的主体；服务令牌为 None。"""
        return self.actor_user

    @property
    def scopes(self) -> str:
        """兼容旧字段：声明的 scope 串（有效集请用 effective_scopes()）。"""
        return ",".join(self.declared_scopes)

    @property
    def label(self) -> str:
        if self.kind == "oauth":
            client_name = getattr(self.client, "name", "") or "client"
            return "oauth:%s" % client_name
        return self.name

    def effective_scopes(self) -> list[str]:
        declared = [scope for scope in self.declared_scopes if is_known_scope(scope)]
        if self.kind == "service":
            return declared
        allowed = set(allowed_scopes_for(self.actor_user))
        if self.kind == "oauth":
            client = self.client
            if client is None or not getattr(client, "enabled", False):
                return []
            allowed &= set(parse_scopes(client.allowed_scopes))
        return [scope for scope in declared if scope in allowed]

    def authorize(self, required_scopes) -> bool:
        required = set(required_scopes or ())
        return not (required - set(self.effective_scopes()))

    def touch(self) -> None:
        """惰性更新 last_used_at（最多一分钟一次），失败不阻断请求。"""
        now = datetime.now()
        if self.last_used_at and now - self.last_used_at < TOUCH_INTERVAL:
            return
        try:
            if self.kind == "oauth":
                from core.models import OAuthToken

                OAuthToken.objects.filter(pk=self.pk).update(last_used_at=now)
            else:
                from core.models import ApiToken

                ApiToken.objects.filter(pk=self.pk).update(last_used_at=now)
            self.last_used_at = now
            if self.source is not None:
                self.source.last_used_at = now
        except Exception:  # noqa: BLE001 —— 用量统计失败不该让业务请求失败
            logger.warning(
                "%s token last_used_at 更新失败 id=%s", self.kind, self.id or "?"
            )


def authenticate(raw: str):
    """按哈希查令牌并校验吊销/到期/绑定账号；无效一律返回 None（不区分原因）。"""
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
        actor = None
        if token.kind == ApiToken.KIND_PAT:
            # 个人令牌绑定用户：账号删除或停用后立即失效。
            if token.user is None or not token.user.is_active:
                return None
            actor = token.user
        return Credential(
            kind=token.kind,
            source=token,
            actor_user=actor,
            declared_scopes=parse_scopes(token.scopes),
            data_scope=token.data_scope,
            label=token.name,
        )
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
    return Credential(
        kind="oauth",
        source=row,
        actor_user=row.user,
        declared_scopes=parse_scopes(row.scopes),
        client=row.client,
        label="oauth:%s" % (row.client.name or "client"),
    )
