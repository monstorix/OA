"""稿件存储结构维护：回收站列 + 存储池列与索引（幂等，可重复执行）。

用法：
    python3 manage.py docstorage --init     # 建列与索引
    python3 manage.py docstorage --check    # 体检，缺失则非零退出
"""

from django.core.management.base import BaseCommand
from django.db import connection

COLUMNS = (
    ("deleted_at", "DATETIME NULL"),
    ("deleted_by", "INT NULL"),
    ("pool", "TINYINT NOT NULL DEFAULT 0"),
)

INDEXES = (
    ("idx_doc_pool_id", "(pool, id)"),
)

OK = "\033[32m✓\033[0m"
BAD = "\033[31m✗\033[0m"


class Command(BaseCommand):
    help = "稿件存储结构（回收站/存储池）的初始化与体检"

    def add_arguments(self, parser):
        parser.add_argument("--init", action="store_true", help="建列与索引")
        parser.add_argument("--check", action="store_true", help="体检，缺失则非零退出")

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

    def handle(self, *args, **opts):
        cols = self._columns()
        idxs = self._indexes()
        problems = []
        for name, _sql in COLUMNS:
            if opts["init"] and name not in cols:
                with connection.cursor() as cur:
                    cur.execute("ALTER TABLE doc ADD COLUMN %s %s" % (name, _sql))
                    self.stdout.write("  新增列 %s" % name)
            mark = OK if name in cols else BAD
            self.stdout.write("  %s 列 %-12s %s" % (mark, name, "就绪" if name in cols else "缺失"))
            if name not in cols:
                problems.append("列缺失")
        for name, columns in INDEXES:
            if opts["init"] and name not in idxs:
                with connection.cursor() as cur:
                    cur.execute("ALTER TABLE doc ADD INDEX %s %s" % (name, columns))
                    self.stdout.write("  新增索引 %s %s" % (name, columns))
            mark = OK if name in idxs else BAD
            self.stdout.write("  %s 索引 %-22s %s" % (mark, name, "就绪" if name in idxs else "缺失"))
            if name not in idxs:
                problems.append("索引缺失")
        if problems:
            self.stdout.write("\n执行 python3 manage.py docstorage --init 后复查")
            raise SystemExit(1)
        self.stdout.write("\n存储结构就绪。")
