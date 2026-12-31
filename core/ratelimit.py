"""轻量级缓存限流（固定窗口）：API / OAuth 端点共用。

使用 Django cache 计数，默认窗口 60 秒。缓存后端故障时选择放行并记一条
告警，避免限流依赖拖垮业务接口；成功计数后的 429 由调用方负责写响应头。
"""

from __future__ import annotations

import logging
import time

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger("oa.api")


def setting_limit(name: str, default: int) -> int:
    """读取整型限流配置；<=0 表示关闭该维度限流。"""
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(0, value)


def allow(bucket: str, *, limit: int, window: int = 60) -> tuple[bool, int]:
    """返回 `(是否放行, 建议重试秒数)`；limit<=0 直接放行。"""
    if limit <= 0:
        return True, 0
    now = int(time.time())
    slot = now // window
    key = "oa:rl:%s:%s" % (bucket, slot)
    try:
        if cache.add(key, 1, window + 5):
            count = 1
        else:
            count = cache.incr(key)
    except Exception:  # noqa: BLE001 —— 缓存故障时限流 fail-open
        logger.warning("rate limit cache unavailable bucket=%s", bucket, exc_info=True)
        return True, 0
    if count <= limit:
        return True, 0
    retry_after = max(1, (slot + 1) * window - now)
    return False, retry_after
