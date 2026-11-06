"""数据库连接目标的统一描述（不打码口令），供管理命令启动时打印。

动机：生产机手动执行 `manage.py install` 时，若环境变量没进进程，
配置会静默回退到 db.toml / 内置默认值，表现为「命令连到了测试库」。
把「连的是哪台、配置来自哪里」直接打出来，这类问题一眼可见。
"""

from __future__ import annotations

import re

from django.conf import settings
from django.db import connection


def _pg_schema(db: dict) -> str:
    """从连接的 `search_path` 取首个 schema。

    同库不同 schema 时，命令写 `public`、服务读 `oa` 会表现为「写入成功但页面
    读不到」，只打印库名无法发现，所以这里把 schema 一并带出。
    """
    options = (db.get("OPTIONS") or {}).get("options") or ""
    match = re.search(r"search_path=([^,\s]+)", options)
    return match.group(1) if match else "public"


def describe() -> str:
    """形如 `gjxt@10.0.0.5:3306/gjxt（MariaDB/MySQL，来源：env×5）`。"""
    db = connection.settings_dict
    if connection.vendor == "postgresql":
        sources = getattr(settings, "PG_CONF_SOURCES", None) or {}
        default_port = "5432"
        label = "PostgreSQL schema=%s" % _pg_schema(db)
    else:
        sources = getattr(settings, "DB_CONF_SOURCES", None) or {}
        default_port = "3306"
        label = "MariaDB/MySQL"
    counts: dict[str, int] = {}
    for src in sources.values():
        counts[src] = counts.get(src, 0) + 1
    summary = "+".join("%s×%d" % (k, v) for k, v in sorted(counts.items())) or "无来源标注"
    return "%s@%s:%s/%s（%s，来源：%s）" % (
        db.get("USER"), db.get("HOST") or "localhost",
        db.get("PORT") or default_port, db.get("NAME"), label, summary,
    )


def is_default(config_key: str) -> bool:
    """某一项是否来自内置默认值（用于提示『未配置』）。"""
    if connection.vendor == "postgresql":
        sources = getattr(settings, "PG_CONF_SOURCES", None) or {}
    else:
        sources = getattr(settings, "DB_CONF_SOURCES", None) or {}
    return sources.get(config_key) == "default"
