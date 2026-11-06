"""数据库索引体检与修复（migrations 之后的兜底命令）。

HANDOVER/13 阶段 1 起，索引写在模型 `Meta.indexes` 并由 `core.0001_initial`
建出；本命令保留为**体检/修复**：老库若当年漏跑 `--apply`，或有人手工删了索引，
仍可用它补齐，不必重建整库。

历史背景：`doc` 表早期只有主键，计分页按 `type=... AND DocData BETWEEN ...`
过滤时走全表扫描，
而 InnoDB 聚集索引会连正文大字段一起读——2 万行时单次查询约 200ms。
实测建 `(type, DocData)` 后执行计划从 `type=ALL rows=20003` 变为
`type=range rows=3`，耗时降到 0~1ms。

用法：
    python3 manage.py dbindex --check     # 只体检，缺失即非零退出（可用于验收）
    python3 manage.py dbindex --apply     # 补齐缺失索引（幂等）
"""

from __future__ import annotations

import sys
import time

from django.core.management.base import BaseCommand
from django.db import connection

# (表, 索引名, 列, 覆盖的查询路径)
INDEXES: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    ("doc", "idx_doc_type_data", ("type", "DocData"),
     "计分/审播单/检索：按类型 + 提交时间范围过滤（全表扫描 → range）"),
    ("doc", "idx_doc_data", ("DocData",),
     "稿件库：只按提交时间排序/过滤时使用"),
    ("doc", "idx_doc_reporter", ("Reporter",),
     "可见范围与按记者过滤（scope/列表/计分）"),
    ("doc", "idx_doc_gjdata", ("gjdata",),
     "按播出日期过滤（稿件库、检索、串联单挑稿）"),
    ("doc", "idx_doc_deleted", ("deleted_at",),
     "回收站：软删列表与 30 天惰性清理（每次进回收站都会扫 deleted_at）"),
)

OK = "\033[32m✓\033[0m"
BAD = "\033[31m✗\033[0m"


class Command(BaseCommand):
    help = "数据库索引体检与创建（幂等）"

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="只体检，缺失则非零退出")
        parser.add_argument("--apply", action="store_true", help="补齐缺失索引")

    # ---------------------------------------------------------------- 内部
    @staticmethod
    def _existing(table: str) -> dict[str, tuple[str, ...]]:
        """索引名 → 按顺序排列的列名（MariaDB / PostgreSQL 各自目录）。"""
        found: dict[str, list[str]] = {}
        with connection.cursor() as cur:
            if connection.vendor == "postgresql":
                # PG 没有 information_schema.statistics；indkey 的顺序就是索引列顺序。
                cur.execute(
                    "SELECT idx.relname, att.attname "
                    "FROM pg_index ix "
                    "JOIN pg_class tbl ON tbl.oid = ix.indrelid "
                    "JOIN pg_namespace ns ON ns.oid = tbl.relnamespace "
                    "JOIN pg_class idx ON idx.oid = ix.indexrelid "
                    "JOIN LATERAL unnest(ix.indkey) WITH ORDINALITY "
                    "  AS keys(attnum, ord) ON TRUE "
                    "JOIN pg_attribute att ON att.attrelid = tbl.oid "
                    "  AND att.attnum = keys.attnum "
                    "WHERE ns.nspname = current_schema() AND tbl.relname = %s "
                    "ORDER BY idx.relname, keys.ord",
                    [table],
                )
            else:
                cur.execute(
                    "SELECT index_name, column_name FROM information_schema.statistics "
                    "WHERE table_schema = DATABASE() AND table_name = %s "
                    "ORDER BY index_name, seq_in_index",
                    [table],
                )
            for name, column in cur.fetchall():
                found.setdefault(name, []).append(column)
        return {name: tuple(cols) for name, cols in found.items()}

    def handle(self, *args, **opts):
        # 建索引在大表上可能数十秒：行缓冲 + 每步 flush，重定向到日志也能实时看到
        try:
            sys.stdout.reconfigure(line_buffering=True)
        except Exception:  # noqa: BLE001
            pass
        apply_missing = opts["apply"]
        missing = []
        for table, name, columns, reason in INDEXES:
            existing = self._existing(table)
            if name in existing:
                ok = existing[name] == columns
                self.stdout.write("  %s %-22s 已存在 %s" % (
                    OK if ok else BAD, name,
                    "" if ok else "但列不符：实际 %s，期望 %s" % (existing[name], columns)))
                continue
            missing.append((table, name, columns, reason))
            self.stdout.write("  %s %-22s 缺失：%s（%s）" % (BAD, name, "+".join(columns), reason))
        self.stdout.flush()

        if not missing:
            self.stdout.write("\n索引齐备。")
            return

        if not apply_missing:
            self.stdout.write("\n共缺 %d 个索引；加 --apply 创建（大表建索引期间建议避开高峰）。"
                              % len(missing))
            raise SystemExit(1)

        started = time.monotonic()
        quote = connection.ops.quote_name
        for index, (table, name, columns, _reason) in enumerate(missing, 1):
            # PG 的 DocData/Reporter 是大小写敏感标识符；统一按后端规则加引号，
            # MariaDB 会生成反引号，PG 生成双引号。
            sql = "CREATE INDEX %s ON %s (%s)" % (
                quote(name), quote(table),
                ", ".join(quote(column) for column in columns))
            self.stdout.write("→ [%d/%d] %s（建索引期间表可读，写入可能短暂阻塞）"
                              % (index, len(missing), sql))
            self.stdout.flush()
            step = time.monotonic()
            with connection.cursor() as cur:
                cur.execute(sql)
            self.stdout.write("  %s 完成（%.1fs）" % (OK, time.monotonic() - step))
            self.stdout.flush()
        self.stdout.write("\n已创建 %d 个索引（总用时 %.1fs）。"
                          % (len(missing), time.monotonic() - started))
