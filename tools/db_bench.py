#!/usr/bin/env python3
"""2 万行夹具与 MariaDB / PostgreSQL 查询基准（迁移研判用）。

只写**一次性测试库** `test_oa_poc`（MariaDB 授权允许 `test_%`），不碰业务库；
PostgreSQL 侧由 `manage.py dbport restore` 灌入独立 schema，跑完可整库丢弃。

用法：
    # 1) 建夹具（20 万行也可：--rows 200000）
    python3 tools/db_bench.py seed --rows 20000

    # 2) 导快照并灌进 PostgreSQL（另开命令，便于观察各阶段）
    MYSQL_DATABASE=test_oa_poc python3 manage.py dbport snapshot --out .cache/snap-20k
    PYTHONPATH=.cache/pylib python3 manage.py dbport restore \
        --from .cache/snap-20k --schema poc_bench --drop \
        --dsn "host=127.0.0.1 dbname=oa_pg user=oa password=…"

    # 3) 对两边跑同一组查询
    python3 tools/db_bench.py bench --pg-schema poc_bench \
        --dsn "host=127.0.0.1 dbname=oa_pg user=oa password=…" --json .cache/bench.json

为什么用"同一个快照"：基准的前提是两边数据**逐字节相同**（dbport 的校验和会
打印出来），否则查询快慢可能只是数据量差异。夹具 seed 用固定随机种子，可复现。
"""

from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import time
from datetime import datetime, timedelta
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 复用项目的 .env 载入逻辑，保证与 manage.py 连同一个库
from manage import _load_dotenv  # noqa: E402

_load_dotenv(os.path.join(ROOT, ".env"))

SCRATCH_DB = "test_oa_poc"

SENTENCES = [
    "今天白天多云转晴，最高气温二十六度，偏北风三到四级。",
    "市气象台发布大风蓝色预警，提醒有关部门做好防范工作。",
    "记者从市交通委获悉，地铁六号线将于年底前开通试运营。",
    "会议指出，要持续优化营商环境，激发市场主体活力。",
    "受冷空气影响，未来三天我市气温将明显下降。",
    "该项目总投资超过三亿元，预计明年上半年建成投产。",
    "社区志愿者走进老人家中，开展冬季送温暖活动。",
    "专家提醒，近期流感高发，市民应注意个人防护。",
    "昨夜今晨，全市普降小雨，局部地区出现暴雨。",
    "学校将于下周组织学生开展社会实践活动。",
    "有关部门正在对事故原因进行调查，善后工作已全面展开。",
    "本次展览共展出作品一百二十余件，涵盖多个门类。",
    "市民可通过手机客户端预约办理相关业务。",
    "企业负责人表示，将加大研发投入，提升产品竞争力。",
    "数据显示，前三季度全市经济运行总体平稳。",
    "天气晴好，公园里游人如织，处处洋溢着节日气氛。",
]


def my_conn(db: str | None = None):
    import pymysql

    user = os.environ.get("MYSQL_USER", "").strip()
    database = (db or os.environ.get("MYSQL_DATABASE", "")).strip()
    if not user or not database:
        raise RuntimeError(
            "拒绝使用内置测试库默认值：请显式设置 MYSQL_USER 与 MYSQL_DATABASE，"
            "或给 my_conn() 传入目标库名（20k 夹具只写 test_oa_poc）"
        )
    return pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=user,
        password=os.environ.get("MYSQL_PASS") or os.environ.get("MYSQL_PASSWORD", ""),
        database=database,
        charset="utf8mb4", autocommit=True,
    )


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------

def seed(rows: int, seed_value: int = 42) -> None:
    from core.search_index import tokens_of

    rnd = random.Random(seed_value)
    conn = my_conn(SCRATCH_DB)
    cur = conn.cursor()
    cur.execute("SET FOREIGN_KEY_CHECKS=0")

    # 1) 复制结构（含生成列、FULLTEXT、外键、索引），保证基准跑在真实结构上
    src = my_conn()
    with src.cursor() as scur:
        scur.execute("SHOW TABLES")
        names = [r[0] for r in scur.fetchall() if not r[0].startswith("_")]
        for name in names:
            scur.execute("SHOW CREATE TABLE `%s`" % name)
            ddl = scur.fetchone()[1]
            cur.execute("DROP TABLE IF EXISTS `%s`" % name)
            cur.execute(ddl)
    src.close()

    # 2) 清空并按固定种子灌数
    for name in names:
        cur.execute("TRUNCATE TABLE `%s`" % name)

    import bcrypt
    pwd = bcrypt.hashpw(b"bench", bcrypt.gensalt(rounds=10)).decode()
    users = [(i, "user%03d" % i, pwd) for i in range(1, 201)]
    cur.executemany(
        "INSERT INTO oauser (id,username,password,sec_q,sec_a,urole,sflk) "
        "VALUES (%s,%s,%s,'','',NULL,NULL)", users)

    tag_names = ["时政", "民生", "经济", "文化", "体育", "科技", "教育", "健康",
                 "天气", "交通", "旅游", "农业", "环保", "法治", "国际", "本地",
                 "视频", "直播", "专题", "评论", "调查", "人物", "社区", "校园",
                 "医院", "市场", "金融", "产业", "乡村", "城市", "应急", "防汛",
                 "消防", "公安", "法院", "检察", "工会", "妇联", "残联", "老龄"]
    cur.executemany(
        "INSERT INTO tags (id,name,color,kind) VALUES (%s,%s,%s,%s)",
        [(i + 1, n, "#%06X" % rnd.randrange(0x1000000), 1 + i % 3)
         for i, n in enumerate(tag_names)])

    start = datetime(2022, 1, 1)
    reporters, doctags = [], []
    t0 = time.time()
    for i in range(1, rows + 1):
        day = start + timedelta(days=rnd.randrange(0, 1400))
        gj = day.replace(hour=0, minute=0, second=0)
        docdata = day + timedelta(hours=rnd.randrange(0, 24),
                                  minutes=rnd.randrange(0, 60),
                                  seconds=rnd.randrange(0, 60))
        n_sent = rnd.randint(3, 12)
        body = "".join(rnd.choice(SENTENCES) for _ in range(n_sent))
        if rnd.random() < 0.1:
            body = "天气" + body
        title = rnd.choice(SENTENCES)[:18] + "（%d）" % (i % 97)
        if rnd.random() < 0.1:
            title = "天气｜" + title
        if i == 12345:            # 罕见词：用来量"高选择性检索"的索引路径
            body += "专项调度演练"
        content = "<p>%s</p>" % body
        cur.execute(
            "INSERT INTO doc (id,DocTitle,DocData,DocContent,gjdata,Reporter,"
            "modder,modtime,status,type,ver,DocTitleTokens,DocTokens,pool,pool_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            [i, title, docdata, content, gj, rnd.randint(1, 200),
             rnd.randint(1, 200), docdata, rnd.randint(0, 2), rnd.randint(0, 1),
             rnd.randint(1, 5), tokens_of(title), tokens_of(content),
             1 if rnd.random() < 0.05 else 0,
             docdata if rnd.random() < 0.05 else None])
        for uid in rnd.sample(range(1, 201), rnd.randint(1, 3)):
            reporters.append((i, uid, Decimal(rnd.randrange(0, 101)) / 10))
        for tid in rnd.sample(range(1, 41), rnd.randint(1, 3)):
            doctags.append((i, tid))
        if len(reporters) > 4000:
            cur.executemany("INSERT INTO doc_reporters (doc_id,user_id,score) "
                            "VALUES (%s,%s,%s)", reporters)
            cur.executemany("INSERT INTO doc_tags (doc_id,tags_id) VALUES (%s,%s)",
                            doctags)
            reporters, doctags = [], []
    if reporters:
        cur.executemany("INSERT INTO doc_reporters (doc_id,user_id,score) "
                        "VALUES (%s,%s,%s)", reporters)
        cur.executemany("INSERT INTO doc_tags (doc_id,tags_id) VALUES (%s,%s)", doctags)

    # 存储池台账留两笔，避免"空表"让页面误判
    cur.execute("INSERT INTO doc_pool_log (created_at,user_id,user_name,action,mode,"
                "cond_text,doc_count,reporter_ids,date_from,date_to) "
                "VALUES (NOW(),1,'admin','archive','reporter','bench',0,'',NULL,NULL)")

    cur.execute("SET FOREIGN_KEY_CHECKS=1")
    for name in ("doc", "doc_tags", "doc_reporters"):
        cur.execute("ANALYZE TABLE `%s`" % name)
    cur.execute("SELECT COUNT(*), SUM(LENGTH(DocTokens)) FROM doc")
    count, token_bytes = cur.fetchone()
    print("夹具就绪：%s / %d 篇 / token 列 %.1f MB / 用时 %.1fs" % (
        SCRATCH_DB, count, (token_bytes or 0) / 1024 / 1024, time.time() - t0))
    cur.close()
    conn.close()


# ---------------------------------------------------------------------------
# 基准
# ---------------------------------------------------------------------------

QUERIES = [
    ("列表首页（管理员 scope=all）",
     'SELECT id, DocTitle, gjdata, status, type FROM doc '
     'WHERE deleted_at IS NULL AND pool=0 ORDER BY id DESC LIMIT 20',
     'SELECT id, "DocTitle", gjdata, status, type FROM doc '
     'WHERE deleted_at IS NULL AND pool=0 ORDER BY id DESC LIMIT 20'),
    ("列表深页（OFFSET 18980）",
     'SELECT id, DocTitle FROM doc WHERE deleted_at IS NULL AND pool=0 '
     'ORDER BY id DESC LIMIT 20 OFFSET 18980',
     'SELECT id, "DocTitle" FROM doc WHERE deleted_at IS NULL AND pool=0 '
     'ORDER BY id DESC LIMIT 20 OFFSET 18980'),
    ("列表按平台筛选",
     'SELECT id, DocTitle FROM doc WHERE type=0 AND deleted_at IS NULL '
     'AND pool=0 ORDER BY DocData DESC LIMIT 20',
     'SELECT id, "DocTitle" FROM doc WHERE type=0 AND deleted_at IS NULL '
     'AND pool=0 ORDER BY "DocData" DESC LIMIT 20'),
    ("计数（列表徽标）",
     'SELECT COUNT(*) FROM doc WHERE deleted_at IS NULL AND pool=0 AND type=0',
     'SELECT COUNT(*) FROM doc WHERE deleted_at IS NULL AND pool=0 AND type=0'),
    ("记者范围（scope=own）",
     'SELECT id, DocTitle FROM doc WHERE Reporter=42 AND deleted_at IS NULL '
     'ORDER BY id DESC LIMIT 20',
     'SELECT id, "DocTitle" FROM doc WHERE "Reporter"=42 AND deleted_at IS NULL '
     'ORDER BY id DESC LIMIT 20'),
    ("计分月报（JOIN 聚合）",
     'SELECT COUNT(*), AVG(dr.score) FROM doc_reporters dr JOIN doc d '
     'ON d.id=dr.doc_id WHERE d.gjdata >= %s AND d.gjdata < %s',
     'SELECT COUNT(*), AVG(dr.score) FROM doc_reporters dr JOIN doc d '
     'ON d.id=dr.doc_id WHERE d.gjdata >= %s AND d.gjdata < %s'),
    ("标签筛选（JOIN，深页）",
     'SELECT d.id, d.DocTitle FROM doc d JOIN doc_tags t ON t.doc_id=d.id '
     'WHERE t.tags_id=7 AND d.deleted_at IS NULL ORDER BY d.id DESC LIMIT 20',
     'SELECT d.id, d."DocTitle" FROM doc d JOIN doc_tags t ON t.doc_id=d.id '
     'WHERE t.tags_id=7 AND d.deleted_at IS NULL ORDER BY d.id DESC LIMIT 20'),
    ("检索：常见词（52% 命中）",
     "SELECT id FROM doc WHERE MATCH(DocTitleTokens, DocTokens) "
     "AGAINST ('+天_气' IN BOOLEAN MODE) LIMIT 20",
     "SELECT id FROM doc WHERE \"DocPlain\" LIKE '%天气%' "
     "OR \"DocTitlePlain\" LIKE '%天气%' LIMIT 20"),
    ("检索：罕见词（1 篇命中）",
     "SELECT id FROM doc WHERE MATCH(DocTitleTokens, DocTokens) "
     "AGAINST ('+专_项 +项_调 +调_度 +度_演 +演_练' IN BOOLEAN MODE) LIMIT 20",
     "SELECT id FROM doc WHERE \"DocPlain\" LIKE '%专项调度演练%' "
     "OR \"DocTitlePlain\" LIKE '%专项调度演练%' LIMIT 20"),
]


def _timeit(fn, iters: int, warmup: int) -> tuple[float, float]:
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(iters):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000)
    samples.sort()
    median = statistics.median(samples)
    p95 = samples[min(len(samples) - 1, int(len(samples) * 0.95))]
    return median, p95


def bench(dsn: str, pg_schema: str, iters: int = 30, warmup: int = 5,
          json_out: str = "") -> None:
    import psycopg

    my = my_conn(SCRATCH_DB)
    pg = psycopg.connect(dsn, autocommit=True)
    with pg.cursor() as cur:
        cur.execute("SET search_path TO %s, public" % pg_schema)
        cur.execute("SET jit = off")   # 小查询不让 JIT 干扰
    myc = my.cursor()
    month = ("2024-01-01 00:00:00", "2024-02-01 00:00:00")
    pmonth = ("2024-01-01", "2024-02-01")

    results = []
    print("%-26s %12s %12s %8s %10s" % (
        "查询", "MariaDB 中位", "PostgreSQL 中位", "倍数", "返回行数"))
    for label, my_sql, pg_sql in QUERIES:
        def run_my():
            myc.execute(my_sql, month if "%s" in my_sql else None)
            myc.fetchall()

        def run_pg():
            with pg.cursor() as c:
                c.execute(pg_sql, pmonth if "%s" in pg_sql else None)
                c.fetchall()

        run_my(); run_pg()
        myc.execute(my_sql, month if "%s" in my_sql else None)
        my_n = len(myc.fetchall())
        with pg.cursor() as c:
            c.execute(pg_sql, pmonth if "%s" in pg_sql else None)
            pg_n = len(c.fetchall())
        my_med, my_p95 = _timeit(run_my, iters, warmup)
        pg_med, pg_p95 = _timeit(run_pg, iters, warmup)
        ratio = pg_med / my_med if my_med else 0
        results.append({"query": label, "mariadb_ms": round(my_med, 2),
                        "mariadb_p95": round(my_p95, 2),
                        "postgresql_ms": round(pg_med, 2),
                        "postgresql_p95": round(pg_p95, 2),
                        "mariadb_rows": my_n, "postgresql_rows": pg_n,
                        "pg_over_my": round(ratio, 2)})
        print("%-26s %10.2fms %10.2fms %7.2fx %5d/%-5d" % (
            label, my_med, pg_med, ratio, my_n, pg_n))

    # 写入：100 行一个事务，测完回滚（不污染夹具）
    rows = [(9000000 + i, "写入基准 %d" % i, "<p>写入基准</p>")
            for i in range(100)]
    from core.search_index import tokens_of

    # 词元在应用层算好：基准只量"数据库写入"，不把 Python 分词算进去
    payload = [(i, t, c_, tokens_of(t), tokens_of(c_)) for i, t, c_ in rows]

    myc.execute("START TRANSACTION")
    t0 = time.perf_counter()
    myc.executemany(
        "INSERT INTO doc (id,DocTitle,DocContent,DocTitleTokens,DocTokens) "
        "VALUES (%s,%s,%s,%s,%s)", payload)
    my_write = (time.perf_counter() - t0) * 1000
    myc.execute("ROLLBACK")

    pg2 = psycopg.connect(dsn)
    with pg2.cursor() as c:
        c.execute("SET search_path TO %s, public" % pg_schema)
        t0 = time.perf_counter()
        c.executemany(
            'INSERT INTO doc (id,"DocTitle","DocContent","DocTitleTokens","DocTokens") '
            'VALUES (%s,%s,%s,%s,%s)', payload)
        pg_write = (time.perf_counter() - t0) * 1000
    pg2.rollback()
    pg2.close()
    print("%-26s %10.2fms %10.2fms %7.2fx %10s" % (
        "写入 100 行（事务）", my_write, pg_write,
        pg_write / my_write if my_write else 0, "100 行"))
    results.append({"query": "写入 100 行（事务）",
                    "mariadb_ms": round(my_write, 2),
                    "postgresql_ms": round(pg_write, 2),
                    "pg_over_my": round(pg_write / my_write, 2)})

    print()
    print("说明：两边数据来自同一份快照（dbport 校验和一致）；SQL 按各引擎惯用法"
          "书写（MariaDB 用 MATCH+bigram，PostgreSQL 用 pg_trgm/LIKE），"
          "不代表逐字相同的 SQL。")
    if json_out:
        with open(json_out, "w", encoding="utf-8") as fh:
            json.dump({"iters": iters, "warmup": warmup, "results": results},
                      fh, ensure_ascii=False, indent=2)
        print("JSON：%s" % json_out)
    my.close()
    pg.close()


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="2 万行夹具与跨引擎基准")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_seed = sub.add_parser("seed")
    p_seed.add_argument("--rows", type=int, default=20000)
    p_seed.add_argument("--random-seed", type=int, default=42)
    p_bench = sub.add_parser("bench")
    p_bench.add_argument("--dsn", required=True)
    p_bench.add_argument("--pg-schema", default="poc_bench")
    p_bench.add_argument("--iters", type=int, default=30)
    p_bench.add_argument("--json", dest="json_out", default="")
    args = ap.parse_args(argv)

    if args.cmd == "seed":
        seed(args.rows, args.random_seed)
    else:
        bench(args.dsn, args.pg_schema, args.iters, json_out=args.json_out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
