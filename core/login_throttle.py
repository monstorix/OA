"""服务端登录限流：按「用户名 + 客户端 IP」落库。

原实现把失败次数放在签名 Cookie 会话里，清 Cookie 即可绕过。这里改成数据库
计数，并保留同样的 5 次 / 5 分钟口径；key 使用 sha256，避免把用户名/IP 明文
写入索引。
"""

from __future__ import annotations

import hashlib
import ipaddress
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.models import LoginAttempt

MAX_FAILS = 5
LOCK_SECONDS = 300
DEFAULT_IP_MAX_FAILS = 20
DEFAULT_REGISTER_MAX_ATTEMPTS = 10


def _setting_int(name: str, default: int) -> int:
    try:
        return max(1, int(getattr(settings, name, default)))
    except (TypeError, ValueError):
        return default


def _parse_ip(value: str) -> str:
    try:
        return ipaddress.ip_address((value or "").strip()).compressed
    except ValueError:
        return ""


def client_ip(request) -> str:
    """取客户端 IP。

    默认只信 REMOTE_ADDR。只有 `OA_TRUST_PROXY=1`（生产由 Apache 反代并设置
    X-Real-IP / 追加 X-Forwarded-For）时，才采信代理头；X-Forwarded-For 取
    最右一段（由可信代理追加），避免客户端自带的伪造前缀。
    """
    remote = _parse_ip(request.META.get("REMOTE_ADDR") or "")
    if getattr(settings, "TRUST_PROXY_HEADERS", False):
        real = _parse_ip(request.META.get("HTTP_X_REAL_IP") or "")
        if real:
            return real
        for part in reversed((request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")):
            forwarded = _parse_ip(part)
            if forwarded:
                return forwarded
    return remote or "unknown"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def throttle_key(username: str, ip: str) -> str:
    value = "%s|%s" % ((username or "").strip().lower(), ip or "unknown")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def username_key(username: str) -> str:
    """按用户名维度计数：攻击者更换 IP 仍受账号维度限流。"""
    return _digest("login-user|%s" % (username or "").strip().lower())


def ip_key(ip: str) -> str:
    """按客户端 IP 维度计数：阻止同一来源撞库/喷洒多个用户名。"""
    return _digest("login-ip|%s" % (ip or "unknown"))


def login_attempt_limits(username: str, ip: str) -> list[tuple[str, int]]:
    """登录失败限流键与阈值：组合键、用户名键、IP 键三维度同时生效。"""
    return [
        (throttle_key(username, ip), MAX_FAILS),
        (username_key(username), _setting_int("LOGIN_USERNAME_MAX_FAILS", MAX_FAILS)),
        (ip_key(ip), _setting_int("LOGIN_IP_MAX_FAILS", DEFAULT_IP_MAX_FAILS)),
    ]


def findpass_key(username: str) -> str:
    """找回密码的失败计数键：按用户名绑定，重启流程/清 Cookie 不清零。"""
    value = "findpass|%s" % (username or "").strip().lower()
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def findpass_ip_key(ip: str) -> str:
    return _digest("findpass-ip|%s" % (ip or "unknown"))


def findpass_attempt_limits(username: str, ip: str) -> list[tuple[str, int]]:
    return [
        (findpass_key(username), MAX_FAILS),
        (findpass_ip_key(ip), _setting_int("FINDPASS_IP_MAX_FAILS", DEFAULT_IP_MAX_FAILS)),
    ]


def register_key(ip: str) -> str:
    """自助注册按 IP 限流：每次提交都计数，避免批量注册。"""
    return _digest("register-ip|%s" % (ip or "unknown"))


def register_max_attempts() -> int:
    return _setting_int("REGISTER_MAX_ATTEMPTS", DEFAULT_REGISTER_MAX_ATTEMPTS)


def lock_seconds_left(key: str) -> int:
    row = LoginAttempt.objects.filter(key=key).values("locked_until").first()
    locked_until = (row or {}).get("locked_until")
    if not locked_until:
        return 0
    return max(0, int((locked_until - timezone.now()).total_seconds()))


def remaining_attempts(key: str, *, max_fails: int | None = None) -> int:
    """剩余可尝试次数；锁定期内返回 0，锁过期视为已重置。"""
    limit = max_fails or MAX_FAILS
    row = LoginAttempt.objects.filter(key=key).values("fails", "locked_until").first()
    if not row:
        return limit
    locked_until = row["locked_until"]
    if locked_until and locked_until > timezone.now():
        return 0
    if locked_until:
        return limit
    return max(0, limit - int(row["fails"] or 0))


def record_failure(key: str, *, max_fails: int | None = None,
                   lock_seconds: int | None = None) -> int:
    """记录一次失败；返回剩余可尝试次数，0 表示已锁定。"""
    limit = max_fails or MAX_FAILS
    lock_for = lock_seconds or LOCK_SECONDS
    now = timezone.now()
    with transaction.atomic():
        # 防止随机用户名/IP 组合让 login_attempts 无限增长；保留 24 小时失败记录。
        LoginAttempt.objects.filter(
            updated_at__lt=now - timedelta(hours=24)
        ).delete()
        attempt, _ = LoginAttempt.objects.select_for_update().get_or_create(key=key)
        if attempt.locked_until and attempt.locked_until > now:
            return 0
        if attempt.locked_until:
            attempt.locked_until = None
            attempt.fails = 0
        attempt.fails += 1
        if attempt.fails >= limit:
            attempt.locked_until = now + timedelta(seconds=lock_for)
            attempt.fails = 0
            attempt.save(update_fields=["fails", "locked_until", "updated_at"])
            return 0
        attempt.save(update_fields=["fails", "locked_until", "updated_at"])
        return limit - attempt.fails


def clear_failures(*keys) -> None:
    cleaned = [key for key in keys if key]
    if cleaned:
        LoginAttempt.objects.filter(key__in=cleaned).delete()
