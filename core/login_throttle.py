"""服务端登录限流：按「用户名 + 客户端 IP」落库。

原实现把失败次数放在签名 Cookie 会话里，清 Cookie 即可绕过。这里改成数据库
计数，并保留同样的 5 次 / 5 分钟口径；key 使用 sha256，避免把用户名/IP 明文
写入索引。
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from core.models import LoginAttempt

MAX_FAILS = 5
LOCK_SECONDS = 300


def client_ip(request) -> str:
    """取客户端 IP；生产由 Nginx 注入 X-Real-IP / X-Forwarded-For。"""
    real = (request.META.get("HTTP_X_REAL_IP") or "").strip()
    if real:
        return real
    forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return forwarded or (request.META.get("REMOTE_ADDR") or "").strip() or "unknown"


def throttle_key(username: str, ip: str) -> str:
    value = "%s|%s" % ((username or "").strip().lower(), ip or "unknown")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def lock_seconds_left(key: str) -> int:
    row = LoginAttempt.objects.filter(key=key).values("locked_until").first()
    locked_until = (row or {}).get("locked_until")
    if not locked_until:
        return 0
    return max(0, int((locked_until - timezone.now()).total_seconds()))


def record_failure(key: str) -> int:
    """记录一次失败；返回剩余可尝试次数，0 表示已锁定。"""
    now = timezone.now()
    with transaction.atomic():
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
