"""检索索引维护：回填 bigram 词元、体检覆盖度，并在缺失时修复列/全文索引。

HANDOVER/13 阶段 1 起，`DocTitleTokens` / `DocTokens` 与 3 个 FULLTEXT 已由
`core.0001_initial` 建出；本命令主要做**历史稿件回填**与体检，`--init`
保留为老库修复入口。

**临时措施**：MariaDB 上游正在加入 ngram 支持（MariaDB/server#6001），待稳定后
本命令连同 `core/search_index.py` 一并拆除，改用原生 `WITH PARSER ngram`。
背景与拆除清单见 `core/search_index.py` 顶部说明与 HANDOVER/08 的 A6。

用法：
    python3 manage.py searchsync --init     # 建两列 + 两个 FULLTEXT 索引（幂等）
    python3 manage.py searchsync            # 回填尚未建索引的稿件（增量，分批）
    python3 manage.py searchsync --all      # 全量重算（改动分词规则后使用）
    python3 manage.py searchsync --check    # 体检：结构 + 未覆盖数量，缺失则非零退出
"""

from __future__ import annotations

import sys

from django.core.management.base import BaseCommand
from django.db import connection

from core.search_index import tokens_of

COLUMNS = (("DocTitleTokens", "MEDIUMTEXT"), ("DocTokens", "MEDIUMTEXT"))
INDEXES = (("ft_doc_title_tokens", "DocTitleTokens"),
           ("ft_doc_tokens", "DocTokens"),
           # 默认范围（标题+正文）必须是双列复合索引：
           # MATCH(a) OR MATCH(b) 无法走 FULLTEXT，会退化为全表扫描
           ("ft_doc_both", "DocTitleTokens, DocTokens"))
BATCH = 200

OK = "\033[32m✓\033[0m"
BAD = "\033[31m✗\033[0m"


class Command(BaseCommand):
    help = "检索索引（bigram + FULLTEXT）的初始化、回填与体检"

    def add_arguments(self, parser):
        parser.add_argument("--init", action="store_true", help="建列与 FULLTEXT 索引")
        parser.add_argument("--all", action="store_true", help="全量重算（不只补空）")
        parser.add_argument("--check", action="store_true", help="只体检，缺失则非零退出")

    # ------------------------------------------------------------------ 结构
    def _columns(self) -> set[str]:
        with connection.cursor() as cur:
            cur.execute("SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema=DATABASE() AND table_name='doc'")
            return {r[0] for r in cur.fetchall()}

    def _fulltexts(self) -> dict[str, set[str]]:
        from core.search_index import fulltext_columns

        return fulltext_columns()

    def _init(self) -> bool:
        changed = False
        have_cols = self._columns()
        for name, sql_type in COLUMNS:
            if name in have_cols:
                continue
            with connection.cursor() as cur:
                cur.execute("ALTER TABLE doc ADD COLUMN %s %s NULL" % (name, sql_type))
            self.stdout.write("  新增列 %s" % name)
            changed = True
        have_idx = self._fulltexts()
        for name, column in INDEXES:
            expected = {part.strip() for part in column.split(",")}
            actual = have_idx.get(name)
            if actual == expected:
                continue
            old = ""
            with connection.cursor() as cur:
                if actual is not None:
                    # 同名但列组成错误（例如 ft_doc_both 只建了标题列）：
                    # 直接沿用会让「正文命中」被 FULLTEXT 预筛静默漏掉。
                    cur.execute("ALTER TABLE doc DROP INDEX %s" % name)
                    old = "（原列：%s）" % (", ".join(sorted(actual)) or "无")
                cur.execute("ALTER TABLE doc ADD FULLTEXT KEY %s (%s)" % (name, column))
            self.stdout.write("  %s FULLTEXT %s(%s)%s" % (
                "重建" if actual is not None else "新增", name, column, old))
            changed = True
        return changed

    # ------------------------------------------------------------------ 回填
    def _pending(self, full: bool, after_id: int) -> list[tuple[int, str, str]]:
        # 统一用 id 游标翻页：`--all` 时条件里没有「已回填」标记，靠游标推进防死循环
        where = "WHERE id > %s" + ("" if full else " AND DocTokens IS NULL")
        with connection.cursor() as cur:
            cur.execute(
                "SELECT id, COALESCE(DocTitle,''), COALESCE(DocContent,'') FROM doc %s "
                "ORDER BY id LIMIT %d" % (where, BATCH), [after_id])
            return cur.fetchall()

    def _sync(self, full: bool) -> int:
        total = 0
        after_id = 0
        while True:
            rows = self._pending(full, after_id)
            if not rows:
                break
            with connection.cursor() as cur:
                for doc_id, title, content in rows:
                    cur.execute(
                        "UPDATE doc SET DocTitleTokens=%s, DocTokens=%s WHERE id=%s",
                        [tokens_of(title), tokens_of(content), doc_id])
            after_id = rows[-1][0]
            total += len(rows)
            self.stdout.write("  已处理 %d 篇" % total)
            self.stdout.flush()
            if len(rows) < BATCH:
                break
        return total

    # ------------------------------------------------------------------ 主流程
    def handle(self, *args, **opts):
        if connection.vendor == "postgresql":
            # PG 检索走 DocPlain + pg_trgm，没有 bigram 词元列；本命令只服务 MariaDB。
            self.stdout.write(
                "PostgreSQL 使用 DocPlain + pg_trgm，无需 bigram 词元；"
                "本命令仅用于 MariaDB。")
            return
        # 回填 2 万篇会跑几分钟：行缓冲，重定向到日志也能逐批看到进度
        try:
            sys.stdout.reconfigure(line_buffering=True)
        except Exception:  # noqa: BLE001
            pass
        if opts["init"]:
            self.stdout.write("初始化检索索引：")
            changed = self._init()
            self.stdout.write("  完成%s" % ("（有变更）" if changed else "（已就绪）"))

        cols = self._columns()
        idxs = self._fulltexts()
        missing_cols = [name for name, _ in COLUMNS if name not in cols]
        missing_idx = [name for name, _ in INDEXES if name not in idxs]
        bad_idx = [
            (name, expected, idxs.get(name))
            for name, column in INDEXES
            for expected in [{part.strip() for part in column.split(",")}]
            if idxs.get(name) not in (None, expected)
        ]

        if opts["check"] or missing_cols or missing_idx or bad_idx:
            for name in missing_cols:
                self.stdout.write("  %s 列 %-16s 缺失" % (BAD, name))
            for name in missing_idx:
                self.stdout.write("  %s 索引 %-16s 缺失" % (BAD, name))
            for name, expected, actual in bad_idx:
                self.stdout.write("  %s 索引 %-16s 列不符：实际 %s / 期望 %s" % (
                    BAD, name, ", ".join(sorted(actual or [])) or "无",
                    ", ".join(sorted(expected))))
            if missing_cols or missing_idx or bad_idx:
                self.stdout.write("\n先执行：python3 manage.py searchsync --init")
                raise SystemExit(1)

        if opts["check"]:
            with connection.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM doc WHERE DocTokens IS NULL")
                pending = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM doc")
                total = cur.fetchone()[0]
            self.stdout.write("  %s 结构就绪；已覆盖 %d/%d 篇" % (
                OK if pending == 0 else BAD, total - pending, total))
            if pending:
                self.stdout.write("\n执行 python3 manage.py searchsync 回填后再验收")
                raise SystemExit(1)
            return

        if opts["all"]:
            self.stdout.write("全量重算中…")
        else:
            self.stdout.write("回填未建索引的稿件…")
        done = self._sync(opts["all"])
        self.stdout.write("完成：本次处理 %d 篇" % done)
