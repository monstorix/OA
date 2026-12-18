"""稿件存储结构体检（PostgreSQL）：回收站与存储池相关列/索引/附属表。

HANDOVER/13 阶段 1 起，这些列/索引/附属表已由 `core.0001_initial` 建出；
本命令保留为**体检**入口（当年跳过了某个版本升级时用），新部署不需要手动跑。
PostgreSQL 下结构由 migrations 管理，`--init` 只提示执行 `migrate`，不执行 DDL。

用法：
    python3 manage.py docstorage --init     # 体检并提示（不执行 DDL）
    python3 manage.py docstorage --check    # 体检，缺失则非零退出
"""

from __future__ import annotations

import sys

from django.core.management.base import BaseCommand
from django.db import connection

# 回收站与存储池相关列：任一缺失都会让列表/归档查询退化或报错。
COLUMNS = ("deleted_at", "deleted_by_id", "pool", "pool_at")
INDEXES = ("idx_doc_pool_id",)
TABLES = ("doc_pool_log",)

OK = "\033[32m✓\033[0m"
BAD = "\033[31m✗\033[0m"
WARN = "\033[33m!\033[0m"


class Command(BaseCommand):
    help = "稿件存储结构（回收站/存储池）的体检"

    def add_arguments(self, parser):
        parser.add_argument("--init", action="store_true", help="体检并提示（不执行 DDL）")
        parser.add_argument("--check", action="store_true", help="体检，缺失则非零退出")

    @staticmethod
    def _line_buffer() -> None:
        """重定向到文件/管道时也按行刷出，别让人干等。"""
        try:
            sys.stdout.reconfigure(line_buffering=True)
        except Exception:  # noqa: BLE001 —— 非 TextIOWrapper（如测试捕获）时忽略
            pass

    def say(self, text: str = "") -> None:
        self.stdout.write(text)
        try:
            self.stdout.flush()
        except Exception:  # noqa: BLE001
            pass

    def handle(self, *args, **opts):
        self._line_buffer()
        with connection.cursor() as cur:
            cols = {
                item.name
                for item in connection.introspection.get_table_description(cur, "doc")
            }
            indexes = set(connection.introspection.get_constraints(cur, "doc"))
        tables = set(connection.introspection.table_names())

        missing_cols = [name for name in COLUMNS if name not in cols]
        missing_idx = [name for name in INDEXES if name not in indexes]
        missing_tables = [name for name in TABLES if name not in tables]

        if opts["init"] and (missing_cols or missing_idx or missing_tables):
            self.say("%s PostgreSQL 下存储结构由 migrations 管理：请执行 "
                     "python3 manage.py migrate（本命令不改 DDL）。" % WARN)

        problems = []
        for name in COLUMNS:
            ok = name in cols
            self.say("  %s 列 %-12s %s" % (OK if ok else BAD, name, "就绪" if ok else "缺失"))
            if not ok:
                problems.append("列缺失")
        for name in INDEXES:
            ok = name in indexes
            self.say("  %s 索引 %-22s %s" % (OK if ok else BAD, name, "就绪" if ok else "缺失"))
            if not ok:
                problems.append("索引缺失")
        for name in TABLES:
            ok = name in tables
            self.say("  %s 表 %-14s %s" % (OK if ok else BAD, name, "就绪" if ok else "缺失"))
            if not ok:
                problems.append("表缺失")

        if problems:
            self.say("\n执行 python3 manage.py migrate 后复查")
            raise SystemExit(1)
        self.say("\n存储结构就绪（PostgreSQL 由 migrations 维护）。")
