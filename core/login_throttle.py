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


def throttle_key(username: str, ip: str) -> str:
    value = "%s|%s" % ((username or "").strip().lower(), ip or "unknown")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def findpass_key(username: str) -> str:
    """找回密码的失败计数键：按用户名绑定，重启流程/清 Cookie 不清零。"""
    value = "findpass|%s" % (username or "").strip().lower()
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def lock_seconds_left(key: str) -> int:
    row = LoginAttempt.objects.filter(key=key).values("locked_until").first()
    locked_until = (row or {}).get("locked_until")
    if not locked_until:
        return 0
    return max(0, int((locked_until - timezone.now()).total_seconds()))


def remaining_attempts(key: str) -> int:
    """剩余可尝试次数；锁定期内返回 0，锁过期视为已重置。"""
    row = LoginAttempt.objects.filter(key=key).values("fails", "locked_until").first()
    if not row:
        return MAX_FAILS
    locked_until = row["locked_until"]
    if locked_until and locked_until > timezone.now():
        return 0
    if locked_until:
        return MAX_FAILS
    return max(0, MAX_FAILS - int(row["fails"] or 0))


def record_failure(key: str) -> int:
    """记录一次失败；返回剩余可尝试次数，0 表示已锁定。"""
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
        if attempt.fails >= MAX_FAILS:
            attempt.locked_until = now + timedelta(seconds=LOCK_SECONDS)
            attempt.fails = 0
            attempt.save(update_fields=["fails", "locked_until", "updated_at"])
            return 0
        attempt.save(update_fields=["fails", "locked_until", "updated_at"])
        return MAX_FAILS - attempt.fails


def clear_failures(key: str) -> None:
    LoginAttempt.objects.filter(key=key).delete()
