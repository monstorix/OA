"""运行环境与版本概览（只读）。

旧站 `admin_res.asp` 把「本地静态资源清单 + 库与组件升级」做成了可操作页面，
升级要改页面源码 —— 每次更新都会与 Git 拉取冲突。按新取向裁剪为**只读概览**：
这里只回答「现在跑的是什么版本、连的哪个库、资源有多少」，不做任何写操作。
"""

from __future__ import annotations

import os
import platform

import django
from django.conf import settings
from django.db import connection

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return "%.1f %s" % (value, unit) if unit != "B" else "%d B" % int(value)
        value /= 1024
    return "%d B" % size


def static_summary() -> tuple[int, str]:
    """static/ 下的文件数与总体积（只统计文件，不含目录）。"""
    count = 0
    total = 0
    for root, _dirs, files in os.walk(STATIC_DIR):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
                count += 1
            except OSError:
                continue
    return count, _human_size(total)


def environment() -> dict:
    db = settings.DATABASES["default"]
    pg = connection.vendor == "postgresql"
    files, size = static_summary()
    info = {
        "app_version": getattr(settings, "APP_VERSION", "—"),
        "django": django.get_version(),
        "python": platform.python_version(),
        "platform": platform.platform().split(" with ")[0],
        "db_engine": "PostgreSQL" if pg else "MySQL",
        "db_server": "%s:%s" % (db.get("HOST") or "localhost",
                                db.get("PORT") or ("5432" if pg else "3306")),
        "db_name": db.get("NAME") or "",
        "db_version": "—",
        "tables": 0,
        "static_files": files,
        "static_size": size,
        "charset": (db.get("OPTIONS") or {}).get("charset", "—"),
    }
    try:
        with connection.cursor() as cur:
            if pg:
                cur.execute("SELECT current_setting('server_version')")
                info["db_version"] = str(cur.fetchone()[0]).split(" ")[0]
                cur.execute(
                    "SELECT COUNT(*) FROM pg_tables WHERE schemaname = current_schema()"
                )
                info["tables"] = int(cur.fetchone()[0] or 0)
                cur.execute("SHOW server_encoding")
                info["charset"] = str(cur.fetchone()[0])
            else:
                cur.execute("SELECT VERSION()")
                info["db_version"] = str(cur.fetchone()[0]).split("-")[0]
                cur.execute(
                    "SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA=DATABASE()"
                )
                info["tables"] = int(cur.fetchone()[0] or 0)
    except Exception:  # noqa: BLE001 —— 概览页不能因取不到版本而 500
        info["db_version"] = "（不可读）"
    return info
