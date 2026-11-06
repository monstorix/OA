#!/usr/bin/env python3
"""PG 切库演练（prod / test 双目标切换，免手动 export 环境变量）。

为什么单独一个脚本：`manage.py` 要求进程里先有 `DJANGO_SETTINGS_MODULE` 与
`OA_PG_*`，在生产机上同时存在生产库和 `oa_rehearsal` 克隆库时，靠手工 export
很容易连错库。这里把「目标 → 配置文件 → 环境变量」一次绑定，并在连上后核对
`current_database()`，连错立刻中止。

用法（默认目标是 test，即克隆演练库）：

    python3 tools/pg_rehearsal.py baseline
    python3 tools/pg_rehearsal.py bench --keyword 新闻 [--with-legacy]
    python3 tools/pg_rehearsal.py migrate --apply
    python3 tools/pg_rehearsal.py verify
    python3 tools/pg_rehearsal.py smoke --uid 1000001
    python3 tools/pg_rehearsal.py rollback --apply
    python3 tools/pg_rehearsal.py health           # 只读体检（生产可随时跑）
    python3 tools/pg_rehearsal.py all --keyword 新闻 --apply

目标与配置：
    prod   → config/postgres.toml        （既有约定，生产库）
    test   → config/postgres.test.toml   （克隆演练库，如 oa_rehearsal）
    --config PATH 可覆盖 --target，指向任意临时配置（自定义目标）

演练顺序（在克隆库上）：
    baseline → migrate --apply → verify → bench → smoke --uid <管理员ID>
    回滚：rollback --apply（只删表达式索引）
          或 rollback --migrate-to 0002 --apply（回退迁移）

安全闸：
    - 写操作（migrate/rollback/smoke）必须带 --apply；
    - target=prod 或库名不像演练库时必须再加 --force；
    - 任何阶段连上的库名与配置不一致 → 直接退出，不继续。

退出码：0 全通过；1 有失败或需要人工确认。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools._env import load_dotenv  # noqa: E402

load_dotenv(str(ROOT / ".env"))

# target → (相对配置路径, 是否允许直接写)
TARGETS = {
    "prod": ("config/postgres.toml", False),
    "test": ("config/postgres.test.toml", True),
}
REHEARSAL_HINT = re.compile(r"(rehearsal|test|clone|copy|poc|demo)", re.I)

OK, WARN, BAD = "\033[32m✓\033[0m", "\033[33m!\033[0m", "\033[31m✗\033[0m"


def say(mark: str, text: str) -> None:
    print("  %s %s" % (mark, text))


TEMPLATE = """[postgres]
database = "oa_rehearsal"
user = "oa"
password = "<口令>"
host = "127.0.0.1"
port = 5432
schema = "oa"
"""


def _read_conf(path: Path, target: str) -> dict:
    import tomllib

    try:
        with path.open("rb") as fh:
            return tomllib.load(fh).get("postgres", {}) or {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        hint = ""
        if target == "test" or "test" in path.name:
            hint = "\n请先创建 %s：\n%s" % (path, TEMPLATE)
        sys.exit("无法读取目标配置 %s：%s%s" % (path, exc, hint))


# 进程内可能已带生产的 OA_PG_*（systemd EnvironmentFile / .env / 手工 export）。
# 这些键必须清掉，否则会盖过 target 指定的 TOML —— 典型事故是「以为连演练库」。
PG_ENV_KEYS = (
    "OA_PG_CONFIG", "OA_PG_DATABASE", "OA_PG_USER", "OA_PG_HOST", "OA_PG_PORT",
    "OA_PG_SCHEMA", "OA_PG_CONN_MAX_AGE", "OA_PG_TIMEOUT",
)


def prepare(args) -> tuple[str, Path, dict]:
    """绑定目标 → 配置 → 环境变量；返回 (target, path, conf)。"""
    target = args.target
    if args.config:
        path = Path(args.config).expanduser()
        if not path.is_absolute():
            path = ROOT / path
        target = "custom"
    else:
        rel, _ = TARGETS[target]
        path = ROOT / rel
    conf = _read_conf(path, target)
    if not conf.get("database"):
        sys.exit("配置 %s 缺少 [postgres] database" % path)

    # 必须在 django.setup() 之前写入，settings_postgres 只读这些变量。
    for key in PG_ENV_KEYS:
        os.environ.pop(key, None)
    # 口令通常不进 TOML（由部署环境提供）；若目标 TOML 明确写了口令，以 TOML 为准，
    # 避免遗留的生产 OA_PG_PASSWORD 盖过演练库口令。
    if conf.get("password"):
        os.environ["OA_PG_PASSWORD"] = str(conf["password"])
    os.environ["OA_PG_CONFIG"] = str(path)
    os.environ["OA_PG_ONLY"] = "1"
    # 不能 setdefault：`.env` 里可能定义了 oa.settings（MariaDB），会抢先生效。
    os.environ["DJANGO_SETTINGS_MODULE"] = "oa.settings_postgres"
    return target, path, conf


def _writeable(target: str, dbname: str, args) -> bool:
    """写操作是否放行（演练库默认允许，生产/陌生库必须 --force）。"""
    expected = TARGETS.get(target, ("", False))[1]
    looks_rehearsal = bool(REHEARSAL_HINT.search(dbname))
    if expected and looks_rehearsal:
        return True
    if target == "custom" and looks_rehearsal:
        return True
    if args.force:
        say(WARN, "已按 --force 在非演练库上执行写操作：%s" % dbname)
        return True
    say(BAD, "拒绝在 %s 上执行写操作（不像演练库）；确需执行请加 --force" % dbname)
    return False


def connect() -> tuple:
    """连上并返回 (connection, 库名, schema, 角色)。"""
    import django

    django.setup()
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT current_database(), current_schema(), current_user")
        dbname, schema, username = cur.fetchone()
    return connection, dbname, schema, username


def check_target(dbname: str, schema: str, conf: dict, target: str) -> None:
    say(OK, "目标 %s → %s（schema=%s）" % (target, dbname, schema))
    if dbname != conf["database"]:
        sys.exit("库名不一致：配置=%s，实际=%s（检查 OA_PG_CONFIG / 环境变量）"
                 % (conf["database"], dbname))
    want_schema = str(conf.get("schema") or "")
    if want_schema and schema != want_schema:
        sys.exit("schema 不一致：配置=%s，实际=%s（schema 可能不存在，或 search_path 被覆盖）"
                 % (want_schema, schema))


# ---------------------------------------------------------------- baseline
def cmd_baseline(connection, conf, args) -> int:
    with connection.cursor() as cur:
        cur.execute("SELECT version()")
        version = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname = current_schema() AND c.relkind IN ('r','p')")
        tables = cur.fetchone()[0]
        try:
            cur.execute('SELECT count(*) FROM "doc"')
            docs = "%s 行" % cur.fetchone()[0]
        except Exception:  # noqa: BLE001
            docs = "（无 doc 表）"
        try:
            cur.execute('SELECT count(*) FROM "oauser"')
            users = "%s 个" % cur.fetchone()[0]
        except Exception:  # noqa: BLE001
            users = "（无 oauser）"
        try:
            cur.execute("SELECT name, applied FROM django_migrations WHERE app='core' ORDER BY id")
            applied = ["%s@%s" % (row[0], str(row[1])[:19]) for row in cur.fetchall()]
        except Exception:  # noqa: BLE001
            applied = []
        cur.execute(
            "SELECT a.attname, coalesce(co.collname, '<database default>') "
            "FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "LEFT JOIN pg_collation co ON co.oid=a.attcollation "
            "WHERE n.nspname=current_schema() AND c.relname='doc' "
            "AND a.attname IN ('DocPlain','DocTitlePlain') AND NOT a.attisdropped")
        collation = ["%s=%s" % (row[0], row[1]) for row in cur.fetchall()]
        cur.execute(
            "SELECT indexname, indexdef FROM pg_indexes "
            "WHERE schemaname=current_schema() AND tablename='doc' AND indexname LIKE '%trgm%'")
        indexes = cur.fetchall()

    say(OK, "数据库：%s" % version.split(" on ")[0])
    say(OK, "规模：%s 张表 / doc %s / oauser %s" % (tables, docs, users))
    say(OK, "已应用迁移：%s" % ("、".join(applied) or "（无）"))
    say(OK, "检索列 collation：%s" % ("、".join(collation) or "（列缺失）"))
    if indexes:
        for name, ddl in indexes:
            say(OK, "trgm 索引 %s：%s" % (name, ddl))
    else:
        say(WARN, "trgm 索引：无（检索仍可用，只是不走索引）")
    return 0


# ---------------------------------------------------------------- bench
def _pattern(keyword: str) -> str:
    return "%" + keyword + "%"


def _timed(cur, sql, params) -> tuple[int, float]:
    start = time.perf_counter()
    cur.execute(sql, params)
    rows = cur.fetchone()[0]
    return rows, (time.perf_counter() - start) * 1000


def cmd_bench(connection, conf, args) -> int:
    kw = args.keyword
    pattern = _pattern(kw)
    title, body = '"DocTitlePlain"', '"DocPlain"'
    new_cond = 'lower({t} COLLATE "C") LIKE %s OR lower({b} COLLATE "C") LIKE %s'.format(
        t=title, b=body)
    old_cond = "{t} LIKE %s OR {b} LIKE %s".format(t=title, b=body)

    with connection.cursor() as cur:
        cur.execute("SET statement_timeout = 0")   # 诊断页不继承 Web 的超时
        hits, ms_new = _timed(cur, 'SELECT count(*) FROM "doc" WHERE ' + new_cond,
                              [pattern, pattern])
        say(OK, "新口径 count：%s 条 / %.1f ms（关键词 %r）" % (hits, ms_new, kw))

        if args.with_legacy:
            hits_old, ms_old = _timed(cur, 'SELECT count(*) FROM "doc" WHERE ' + old_cond,
                                      [pattern, pattern])
            say(OK, "旧口径 count：%s 条 / %.1f ms" % (hits_old, ms_old))

        title_case = 'CASE WHEN lower({t} COLLATE "C") LIKE %s THEN 1 ELSE 0 END'.format(t=title)
        page_sql = (
            'SELECT id FROM "doc" WHERE ' + new_cond +
            " ORDER BY " + title_case + " DESC, id DESC LIMIT 20"
        )
        start = time.perf_counter()
        cur.execute(page_sql, [pattern, pattern, pattern])
        rows = cur.fetchall()
        ms_page = (time.perf_counter() - start) * 1000
        say(OK, "首页（含标题优先排序）：%d 行 / %.1f ms" % (len(rows), ms_page))

        start = time.perf_counter()
        cur.execute('SELECT id FROM "doc" ORDER BY id DESC OFFSET %s LIMIT 20', [args.offset])
        deep = cur.fetchall()
        ms_deep = (time.perf_counter() - start) * 1000
        say(OK, "深分页 offset=%d：%d 行 / %.1f ms" % (args.offset, len(deep), ms_deep))

        cur.execute("EXPLAIN (ANALYZE, BUFFERS, COSTS OFF) SELECT count(*) FROM \"doc\" "
                    "WHERE " + new_cond, [pattern, pattern])
        plan = [row[0] for row in cur.fetchall()]
    used = any("Bitmap Index Scan" in line or "Index Scan" in line for line in plan)
    say(OK if used else WARN, "执行计划：%s" % ("已用索引" if used else "顺序扫描（无可用索引）"))
    for line in plan:
        print("      " + line)
    return 0


# ---------------------------------------------------------------- migrate
def cmd_migrate(connection, conf, args, target) -> int:
    from django.core.management import call_command

    with connection.cursor() as cur:
        cur.execute("SELECT current_database()")
        dbname = cur.fetchone()[0]
    if args.apply and not _writeable(target, dbname, args):
        return 1

    print("计划：")
    try:
        call_command("migrate", plan=True, verbosity=2)
    except SystemExit as exc:
        say(BAD, "migrate --plan 失败（%s）" % exc)
        return 1
    if not args.apply:
        say(WARN, "仅打印计划；加 --apply 才会执行")
        return 0
    try:
        call_command("migrate", interactive=False, verbosity=2)
    except SystemExit as exc:
        say(BAD, "migrate 失败（%s）；按演练手册回滚后再试" % exc)
        return 1
    say(OK, "migrate 完成")
    return 0


# ---------------------------------------------------------------- verify
def cmd_verify(connection, conf, args, target) -> int:
    from django.core.management import call_command

    failures = 0
    with connection.cursor() as cur:
        cur.execute(
            "SELECT a.attname, coalesce(co.collname, '<database default>') "
            "FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "LEFT JOIN pg_collation co ON co.oid=a.attcollation "
            "WHERE n.nspname=current_schema() AND c.relname='doc' "
            "AND a.attname IN ('DocPlain','DocTitlePlain') AND NOT a.attisdropped")
        rows = cur.fetchall()
        ok_ci = all(name == "oa_ci" for _, name in rows) and len(rows) == 2
        say(OK if ok_ci else BAD, "collation：%s（期望两列均为 oa_ci）"
            % "、".join("%s=%s" % (n, c) for n, c in rows))
        failures += 0 if ok_ci else 1

        cur.execute("SELECT indexname FROM pg_indexes WHERE schemaname=current_schema() "
                    "AND tablename='doc' AND indexname IN "
                    "('idx_doc_plain_trgm','idx_doc_title_trgm')")
        have = {row[0] for row in cur.fetchall()}
        say(OK if len(have) == 2 else WARN, "trgm 索引：%d/2 就绪%s" % (
            len(have), "" if len(have) == 2 else "（0003 可能已安全跳过）"))

    for label, argv in (
        ("install --check", ("install",)),
        ("docstorage --check", ("docstorage",)),
        ("dbindex --check", ("dbindex",)),
        ("legacy check", ("legacy", "check")),
    ):
        print("\n[%s]" % label)
        kwargs = {"check": True} if label.endswith("--check") else {}
        try:
            call_command(*argv, **kwargs)
        except SystemExit as exc:
            say(BAD, "%s 返回 %s" % (label, exc.code))
            failures += 1
        except Exception as exc:  # noqa: BLE001
            say(BAD, "%s 异常：%s" % (label, str(exc)[:120]))
            failures += 1
    return 0 if failures == 0 else 1


# ---------------------------------------------------------------- smoke
def cmd_smoke(connection, conf, args, target) -> int:
    if not args.uid:
        say(BAD, "缺少 --uid（管理员账号 ID）")
        return 1
    if not args.apply:
        say(WARN, "smoke 会写测试稿件（自清理）；加 --apply 执行")
        return 0
    with connection.cursor() as cur:
        cur.execute("SELECT current_database()")
        dbname = cur.fetchone()[0]
    if not _writeable(target, dbname, args):
        return 1
    env = dict(os.environ, REGRESS_SETTINGS="oa.settings_postgres", REGRESS_UID=str(args.uid))
    proc = subprocess.run([sys.executable, str(ROOT / "tools" / "regress.py"), "-v"],
                          cwd=str(ROOT), env=env)
    say(OK if proc.returncode == 0 else BAD, "regress 退出码 %d" % proc.returncode)
    return proc.returncode


# ---------------------------------------------------------------- rollback
def cmd_rollback(connection, conf, args, target) -> int:
    from django.core.management import call_command

    with connection.cursor() as cur:
        cur.execute("SELECT current_database()")
        dbname = cur.fetchone()[0]
    if args.apply and not _writeable(target, dbname, args):
        return 1

    if args.migrate_to:
        if not args.apply:
            say(WARN, "将执行 manage.py migrate core %s（加 --apply 执行）" % args.migrate_to)
            return 0
        call_command("migrate", "core", args.migrate_to, interactive=False)
        say(OK, "已回退到 core.%s" % args.migrate_to)
        return 0

    sql = ("DROP INDEX IF EXISTS idx_doc_plain_trgm; "
           "DROP INDEX IF EXISTS idx_doc_title_trgm")
    if not args.apply:
        say(WARN, "将执行：%s（加 --apply 执行）" % sql)
        return 0
    with connection.cursor() as cur:
        cur.execute(sql)
    say(OK, "已删除 trgm 表达式索引（功能不受影响，只影响检索速度）")
    return 0


# ---------------------------------------------------------------- health
def _pretty_size(num: int) -> str:
    value = float(num)
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return "%.1f %s" % (value, unit)
        value /= 1024
    return "%d B" % num


def cmd_health(connection, conf, args) -> int:
    """只读体检：容量、连接、锁、长查询、序列、触发器、索引与统计。"""
    warns: list[str] = []
    bads: list[str] = []

    def attempt(sql, params=None):
        """单项探测失败只告警，不让整页体检中断。"""
        try:
            with connection.cursor() as cur:
                cur.execute(sql, params or [])
                return cur.fetchall()
        except Exception as exc:  # noqa: BLE001
            say(WARN, "查询失败：%s" % str(exc).split("\n")[0][:100])
            return []

    head = attempt("SELECT current_database(), current_schema(), current_user, "
                   "current_setting('server_version')")
    if head:
        say(OK, "连接：%s@%s schema=%s · PostgreSQL %s" % (
            head[0][2], head[0][0], head[0][1], head[0][3]))

    db_size = attempt("SELECT pg_database_size(current_database())")
    if db_size:
        say(OK, "库容量：%s" % _pretty_size(int(db_size[0][0])))
    doc_size = attempt(
        "SELECT pg_total_relation_size('doc'), pg_relation_size('doc'), "
        "pg_indexes_size('doc')")
    if doc_size:
        total, heap, idx = (int(x) for x in doc_size[0])
        say(OK, "doc：总 %s（堆 %s / 索引 %s）"
            % (_pretty_size(total), _pretty_size(heap), _pretty_size(idx)))

    params = attempt("SELECT name, setting, coalesce(unit, '') FROM pg_settings "
                     "WHERE name IN ('wal_level','archive_mode','shared_buffers','work_mem')")
    if params:
        say(OK, "参数：%s" % " / ".join("%s=%s%s" % row for row in params))

    conns = attempt(
        "SELECT current_setting('max_connections')::int, count(*), "
        "count(*) FILTER (WHERE state = 'active'), "
        "count(*) FILTER (WHERE state = 'idle in transaction'), "
        "count(*) FILTER (WHERE wait_event_type = 'Lock') "
        "FROM pg_stat_activity")
    if conns:
        limit, used, active, idle_tx, lock_wait = conns[0]
        say(OK, "连接：%s/%s（活跃 %s，idle in tx %s，等锁 %s）"
            % (used, limit, active, idle_tx, lock_wait))
        if limit and used >= int(limit) * 0.8:
            warns.append("连接数已用 %.0f%%（%s/%s）" % (used * 100.0 / limit, used, limit))
        if idle_tx:
            warns.append("存在 %s 个 idle in transaction 会话（可能持有锁）" % idle_tx)
        if lock_wait:
            warns.append("有 %s 个会话在等锁" % lock_wait)

    long_q = attempt(
        "SELECT pid, round(extract(epoch FROM now() - query_start))::int, "
        "left(regexp_replace(query, '\\s+', ' ', 'g'), 70) "
        "FROM pg_stat_activity "
        "WHERE datname = current_database() AND state = 'active' "
        "AND pid <> pg_backend_pid() "
        "AND now() - query_start > interval '5 seconds' "
        "ORDER BY query_start LIMIT 5")
    if long_q:
        for pid, secs, sql in long_q:
            warns.append("长查询 %ss（pid %s）：%s" % (secs, pid, sql))

    seq = attempt("SELECT last_value, is_called FROM doc_id_seq")
    max_id = attempt("SELECT COALESCE(MAX(id), 0) FROM doc")
    doc_exists = bool(max_id)
    if seq and doc_exists:
        last_value, is_called = seq[0]
        next_id = int(last_value) + (1 if is_called else 0)
        highest = int(max_id[0][0])
        say(OK, "序列：下一个 %s / MAX(id) %s" % (next_id, highest))
        if next_id <= highest:
            bads.append("序列落后于 MAX(id)（下一个 %s ≤ %s），新稿会撞主键"
                        % (next_id, highest))

    trig = attempt("SELECT tgname, tgenabled FROM pg_trigger "
                   "WHERE tgrelid = 'doc'::regclass AND NOT tgisinternal")
    if doc_exists:
        if trig:
            say(OK, "生成列触发器：%s" % "、".join("%s(%s)" % row for row in trig))
        else:
            bads.append("doc 缺少生成列触发器（DocPlain/DocTitlePlain 不会随正文更新）")

    ext = attempt("SELECT extversion FROM pg_extension WHERE extname = 'pg_trgm'")
    say(OK if ext else WARN, "pg_trgm：%s" % (ext[0][0] if ext else "未安装（检索只走顺序扫描）"))
    if doc_exists:
        idx = attempt("SELECT indexname FROM pg_indexes "
                      "WHERE schemaname = current_schema() AND tablename = 'doc' "
                      "AND indexname IN ('idx_doc_plain_trgm','idx_doc_title_trgm')")
        have = {row[0] for row in idx}
        say(OK if len(have) == 2 else WARN,
            "trgm 表达式索引：%d/2%s" % (len(have), "" if len(have) == 2 else "（0003 可能被跳过）"))
        if len(have) != 2:
            warns.append("trgm 表达式索引不完整（%s）" % "、".join(sorted(have) or ["无"]))

        coll = attempt(
            "SELECT a.attname, coalesce(co.collname, '<database default>') "
            "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "LEFT JOIN pg_collation co ON co.oid = a.attcollation "
            "WHERE n.nspname = current_schema() AND c.relname = 'doc' "
            "AND a.attname IN ('DocPlain','DocTitlePlain') AND NOT a.attisdropped")
        ok_ci = len(coll) == 2 and all(name == "oa_ci" for _, name in coll)
        say(OK if ok_ci else WARN, "检索列 collation：%s"
            % ("、".join("%s=%s" % row for row in coll) or "（列缺失）"))
        if not ok_ci:
            warns.append("检索列 collation 不是 oa_ci（大小写不敏感语义可能退化）")

        stats = attempt(
            "SELECT n_live_tup, n_dead_tup, last_autovacuum, last_autoanalyze "
            "FROM pg_stat_user_tables WHERE schemaname = current_schema() "
            "AND relname = 'doc'")
        if stats:
            live, dead, vacuum, analyze = stats[0]
            say(OK, "统计：活 %s / 死 %s；autovacuum %s；autoanalyze %s"
                % (live, dead, vacuum or "—", analyze or "—"))
            if live and int(dead) * 5 >= int(live) * 2:
                warns.append("死元组偏高（%s/%s），建议关注 autovacuum" % (dead, live))

    pss = attempt("SELECT extversion FROM pg_extension WHERE extname = 'pg_stat_statements'")
    say(OK if pss else WARN, "pg_stat_statements：%s"
        % (pss[0][0] if pss else "未安装（慢查询需靠日志）"))

    if bads:
        for msg in bads:
            say(BAD, msg)
        return 1
    for msg in warns:
        say(WARN, msg)
    return 0


# ---------------------------------------------------------------- main
def main() -> int:
    parser = argparse.ArgumentParser(description="PG 切库演练（prod/test 目标切换）")
    parser.add_argument("command", choices=[
        "baseline", "bench", "migrate", "verify", "smoke", "rollback", "health", "all"])
    parser.add_argument("--target", choices=sorted(TARGETS), default="test",
                        help="prod=生产（config/postgres.toml）；test=演练库（默认）")
    parser.add_argument("--config", default="", help="自定义配置文件（覆盖 --target）")
    parser.add_argument("--keyword", default="新闻", help="bench 用的检索词")
    parser.add_argument("--with-legacy", action="store_true",
                        help="bench 额外跑旧口径 LIKE（大表可能数十秒~数分钟）")
    parser.add_argument("--offset", type=int, default=9000, help="深分页 offset")
    parser.add_argument("--uid", type=int, default=0, help="smoke 用的管理员账号 ID")
    parser.add_argument("--migrate-to", default="", help="rollback 的目标迁移（如 0002）")
    parser.add_argument("--apply", action="store_true", help="真正执行写操作")
    parser.add_argument("--force", action="store_true", help="允许在非演练库上写")
    args = parser.parse_args()

    target, path, conf = prepare(args)
    connection, dbname, schema, username = connect()
    check_target(dbname, schema, conf, target)
    print("配置：%s（%s）" % (path, "显式" if args.config else "target=%s" % target))
    print("连接：%s@%s schema=%s" % (username, dbname, schema))

    handlers = {
        "baseline": lambda a: cmd_baseline(connection, conf, a),
        "bench": lambda a: cmd_bench(connection, conf, a),
        "migrate": lambda a: cmd_migrate(connection, conf, a, target),
        "verify": lambda a: cmd_verify(connection, conf, a, target),
        "smoke": lambda a: cmd_smoke(connection, conf, a, target),
        "rollback": lambda a: cmd_rollback(connection, conf, a, target),
        "health": lambda a: cmd_health(connection, conf, a),
    }
    if args.command == "all":
        steps = [
            ("baseline", lambda a: cmd_baseline(connection, conf, a)),
            ("migrate", lambda a: cmd_migrate(connection, conf, a, target)),
            ("verify", lambda a: cmd_verify(connection, conf, a, target)),
            ("bench", lambda a: cmd_bench(connection, conf, a)),
            ("health", lambda a: cmd_health(connection, conf, a)),
        ]
        code = 0
        for name, fn in steps:
            print("\n=== %s ===" % name)
            rc = fn(args)
            code = code or rc
            if rc:
                print("\n%s 失败，后续步骤中止" % name)
                return code
        return code
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
