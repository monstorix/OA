"""系统操作日志：统一写入入口与展示辅助。

只记录成功的写操作，调用方应放在与业务改动相同的 `transaction.atomic()` 内。
不记录密码、令牌明文、稿件正文与表单原始 POST；批量动作只写一条汇总。
"""

from __future__ import annotations

from datetime import datetime

# 分类键与展示名（顺序即系统日志页筛选项顺序）
CATEGORY_LABELS: dict[str, str] = {
    "site": "站点配置",
    "user": "账号与权限",
    "review": "审核流程",
    "resource": "内容资源",
    "pool": "存储池",
    "api": "API 与授权",
    "doc": "回收站",
}

CATEGORY_TONES: dict[str, str] = {
    "site": "theme-secondary",
    "user": "theme-primary",
    "review": "theme-info",
    "resource": "theme-success",
    "pool": "theme-warning",
    "api": "theme-danger",
    "doc": "theme-danger",
}

CATEGORY_CHOICES: tuple[tuple[str, str], ...] = tuple(CATEGORY_LABELS.items())


def category_label(key: str) -> str:
    return CATEGORY_LABELS.get(key, key or "其他")


def category_tone(key: str) -> str:
    return CATEGORY_TONES.get(key, "theme-secondary")


def decorate(log):
    """给日志行补上模板直接可用的展示字段。"""
    log.category_label = category_label(log.category)
    log.category_tone = category_tone(log.category)
    log.actor_display = log.actor_name or "—"
    return log


def log_event(
    *,
    actor=None,
    actor_id=None,
    actor_name: str = "",
    category: str,
    action: str,
    summary: str,
    target_type: str = "",
    target_id=None,
    target_label: str = "",
    detail: dict | None = None,
    created_at: datetime | None = None,
) -> None:
    """落一条系统日志；调用方负责事务边界与敏感信息脱敏。"""
    from core.models import SystemLog

    if actor is not None:
        if actor_id is None:
            actor_id = getattr(actor, "id", None)
        if not actor_name:
            actor_name = getattr(actor, "username", "") or ""
    SystemLog.objects.create(
        created_at=created_at or datetime.now(),
        actor_id=actor_id or None,
        actor_name=(actor_name or "")[:64],
        category=(category or "")[:24],
        action=(action or "")[:32],
        summary=(summary or "")[:255],
        target_type=(target_type or "")[:32],
        target_id=target_id,
        target_label=(target_label or "")[:128],
        detail=detail if isinstance(detail, dict) else {},
    )


def recent_logs(limit: int = 6) -> list:
    """管理概览「系统动态」用的最近日志。"""
    from core.models import SystemLog

    return [decorate(log) for log in SystemLog.objects.all()[:limit]]
