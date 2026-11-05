"""稿件存储结构体检与修复：回收站列 + 存储池列与索引（幂等）。

HANDOVER/13 阶段 1 起，这些列/索引已由 `core.0001_initial` 建出；本命令保留为
**老库修复/体检**入口（当年跳过了某个版本升级时用），新部署不需要手动跑。

用法：
    python3 manage.py docstorage --init     # 补缺列与索引
    python3 manage.py docstorage --check    # 体检，缺失则非零退出

进度输出：DDL 在 2 万行以上的表上可能耗时数十秒，这里**逐步先报「要做什么」再执行**，
并在每步后 flush（同时把 stdout 设为行缓冲）。原因：`manage.py … > log` 时 Python 默认
块缓冲，旧实现要等命令结束才一次性吐出全部输出，运维会以为卡死。
"""

import sys
import time

from django.core.management.base import BaseCommand
from django.db import connection

COLUMNS = (
    ("deleted_at", "DATETIME NULL"),
    ("deleted_by", "INT NULL"),
    ("pool", "TINYINT NOT NULL DEFAULT 0"),
    # 入库时间：总览里「该记者最近一篇何时进冷备」直接取 MAX(pool_at)，
    # 按记者/按日期两种归档口径都成立（台账只能按记者归属）。
    ("pool_at", "DATETIME NULL"),
)

INDEXES = (
    ("idx_doc_pool_id", "(pool, id)"),
)

# 附属表：与 doc 的存储状态配套。`doc.pool` 只反映「现在」，操作历史要看这张台账。
TABLES = (
    (
        "doc_pool_log",
        """CREATE TABLE IF NOT EXISTS doc_pool_log (
  id BIGINT NOT NULL AUTO_INCREMENT,
  created_at DATETIME NOT NULL,
  user_id INT NOT NULL,
  user_name VARCHAR(64) NOT NULL DEFAULT '',
  action VARCHAR(16) NOT NULL,
  mode VARCHAR(16) NOT NULL DEFAULT '',
  cond_text VARCHAR(255) NOT NULL DEFAULT '',
  doc_count INT NOT NULL DEFAULT 0,
  reporter_ids VARCHAR(255) NOT NULL DEFAULT '',
  date_from DATE NULL,
  date_to DATE NULL,
  PRIMARY KEY (id),
  KEY idx_pool_log_time (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
)

OK = "\033[32m✓\033[0m"
BAD = "\033[31m✗\033[0m"
WARN = "\033[33m!\033[0m"


class Command(BaseCommand):
    help = "稿件存储结构（回收站/存储池）的初始化与体检"

    def add_arguments(self, parser):
        parser.add_argument("--init", action="store_true", help="建列与索引")
        parser.add_argument("--check", action="store_true", help="体检，缺失则非零退出")

    # ---------------------------------------------------------------- 输出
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

    # ---------------------------------------------------------------- 探测
    def _columns(self) -> set:
        with connection.cursor() as cur:
            cur.execute("SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema=DATABASE() AND table_name=%s", ["doc"])
            return {r[0] for r in cur.fetchall()}

    def _indexes(self) -> set:
        with connection.cursor() as cur:
            cur.execute("SELECT DISTINCT index_name FROM information_schema.statistics "
                        "WHERE table_schema=DATABASE() AND table_name=%s", ["doc"])
            return {r[0] for r in cur.fetchall()}

    def _tables(self) -> set:
        with connection.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema=DATABASE()")
            return {r[0] for r in cur.fetchall()}

    def _row_count(self) -> int:
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM doc")
                return int(cur.fetchone()[0])
        except Exception:  # noqa: BLE001 —— 只用于提示，取不到不影响主流程
            return 0

    # ---------------------------------------------------------------- 入口
    def handle(self, *args, **opts):
        self._line_buffer()
        started = time.monotonic()

        cols = self._columns()
        idxs = self._indexes()
        todo_cols = [name for name, _ in COLUMNS if name not in cols]
        todo_idx = [name for name, _ in INDEXES if name not in idxs]
        rows = self._row_count()

        if opts["init"]:
            self.say("表 doc：%s 行；待添加 列 %d 个、索引 %d 个。"
                     % ("{:,}".format(rows), len(todo_cols), len(todo_idx)))
            if not todo_cols and not todo_idx:
                self.say("结构已就绪，无需变更。")
            elif rows >= 10000:
                self.say("%s 大表：每个 DDL 可能需数秒到数十秒，期间不要中断（中断会回滚，可重跑）。"
                         % WARN)
            self.say()

        problems = []
        # 附属表用 CREATE TABLE IF NOT EXISTS：秒级、不动 doc 大表，可安全重复执行
        tables = self._tables()
        for name, ddl in TABLES:
            if opts["init"] and name not in tables:
                self.say("→ 创建表 %s" % name)
                step = time.monotonic()
                with connection.cursor() as cur:
                    cur.execute(ddl)
                self.say("  %s 完成（%.1fs）" % (OK, time.monotonic() - step))
                tables.add(name)
            mark = OK if name in tables else BAD
            self.say("  %s 表 %-14s %s" % (mark, name, "就绪" if name in tables else "缺失"))
            if name not in tables:
                problems.append("表缺失")
        self.say()

        for index, (name, ddl) in enumerate(COLUMNS, 1):
            if opts["init"] and name not in cols:
                self.say("→ [%d/%d] 添加列 %s：%s"
                         % (index, len(COLUMNS), name, ddl))
                step = time.monotonic()
                with connection.cursor() as cur:
                    cur.execute("ALTER TABLE doc ADD COLUMN %s %s" % (name, ddl))
                self.say("  %s 完成（%.1fs）" % (OK, time.monotonic() - step))
                cols.add(name)
            mark = OK if name in cols else BAD
            self.say("  %s 列 %-12s %s" % (mark, name, "就绪" if name in cols else "缺失"))
            if name not in cols:
                problems.append("列缺失")

        self.say()
        for index, (name, columns) in enumerate(INDEXES, 1):
            if opts["init"] and name not in idxs:
                self.say("→ [%d/%d] 创建索引 %s %s（建索引期间表可读，写入可能短暂阻塞）"
                         % (index, len(INDEXES), name, columns))
                step = time.monotonic()
                with connection.cursor() as cur:
                    cur.execute("ALTER TABLE doc ADD INDEX %s %s" % (name, columns))
                self.say("  %s 完成（%.1fs）" % (OK, time.monotonic() - step))
                idxs.add(name)
            mark = OK if name in idxs else BAD
            self.say("  %s 索引 %-22s %s" % (mark, name, "就绪" if name in idxs else "缺失"))
            if name not in idxs:
                problems.append("索引缺失")

        if problems:
            self.say("\n执行 python3 manage.py docstorage --init 后复查")
            raise SystemExit(1)
        self.say("\n存储结构就绪（总用时 %.1fs）。" % (time.monotonic() - started))
