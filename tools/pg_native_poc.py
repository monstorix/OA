#!/usr/bin/env python3
"""Django 5.2 原生模型 → PostgreSQL 的可行性验证（一次性演练脚本）。

回答 HANDOVER/13 的核心问题：**不用手写 DDL，Django 原生能不能表达这套结构？**
脚本在独立的 schema（默认 `poc_native`）里用 `schema_editor` 真实建表，覆盖：

- `GeneratedField(db_persist=True)`：DocPlain / DocTitlePlain 生成列；
- `CompositePrimaryKey`（Django 5.2 新增）：doc_tags / doc_reporters 的复合主键；
- 真正的 `ForeignKey`（旧模型为了 `managed=False` 只存整数列）；
- `CheckConstraint` / `Index`（旧库用 dbindex 命令手工建）。

跑完打印 Django 生成的 DDL，并做一次 ORM 读写，证明"原生模型可直接工作"。
**不能**由模型表达的（FULLTEXT → pg_trgm GIN、ICU 排序规则、序列起始值）
单独列出，这些留给 migrations 里的 `RunSQL`。

    OA_PG_SCHEMA=poc_native OA_PG_PASSWORD=… PYTHONPATH=/path/to/psycopg \
        python3 tools/pg_native_poc.py [--keep]

依赖：PostgreSQL 18（本机已装）+ psycopg；schema 需可创建。
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings_postgres")

import django  # noqa: E402

django.setup()

from django.db import connection, models  # noqa: E402
from django.db.models import CheckConstraint, F, Func, Index, Q  # noqa: E402

SCHEMA = os.environ.get("OA_PG_SCHEMA", "poc_native")


# ---------------------------------------------------------------------------
# 原生模型（app_label 只用于区分，不注册进 INSTALLED_APPS 也可建表）
# ---------------------------------------------------------------------------

class NaiveDateTimeField(models.DateTimeField):
    """与旧库 datetime 完全对齐：不带时区的墙上时间。

    Django 的 PostgreSQL 后端把 DateTimeField 生成为 `timestamp with time zone`，
    对 USE_TZ=False 的旧站数据会引入时区换算（会话 TZ 一变值就变）。显式覆盖
    `db_type` 才能与 MariaDB 的 datetime 一一对应；若将来改 USE_TZ=True，再
    整体切回 timestamptz。
    """

    def db_type(self, connection):
        return "timestamp without time zone"


class OaUser(models.Model):
    id = models.AutoField(primary_key=True)
    username = models.CharField(max_length=20, null=True, blank=True)
    password = models.CharField(max_length=225, null=True, blank=True)
    sec_q = models.CharField(max_length=100, null=True, blank=True)
    sec_a = models.CharField(max_length=225, null=True, blank=True)

    class Meta:
        app_label = "native_poc"
        managed = True
        db_table = "oauser"


class Doc(models.Model):
    id = models.AutoField(primary_key=True)
    DocTitle = models.TextField(null=True, blank=True)
    DocData = NaiveDateTimeField(null=True, blank=True)
    DocContent = models.TextField(null=True, blank=True)
    gjdata = NaiveDateTimeField(null=True, blank=True)
    Reporter = models.IntegerField(null=True, blank=True)
    modder = models.IntegerField(null=True, blank=True)
    modtime = NaiveDateTimeField(null=True, blank=True)
    status = models.BigIntegerField(null=True, blank=True)
    type = models.BigIntegerField(null=True, blank=True)
    ver = models.IntegerField(default=1)
    deleted_at = NaiveDateTimeField(null=True, blank=True)
    deleted_by = models.IntegerField(null=True, blank=True)
    pool = models.SmallIntegerField(default=0)

    # Django 5.0+：STORED 生成列。表达式用 PostgreSQL 的 4 参数 regexp_replace
    # （MariaDB 的 3 参数默认全替换，PG 必须显式 'g'）。
    DocTitlePlain = models.GeneratedField(
        expression=Func(
            Func(F("DocTitle"),
                 function="REGEXP_REPLACE",
                 template="regexp_replace(COALESCE(%(expressions)s,''), "
                          "'[[:space:]　\\u0085\\u00A0\\u00AD\\u180E\\u2007"
                          "\\u200B\\u200C\\u200D\\u202F\\u2060\\uFEFF]+', '', 'g')"),
            function="REGEXP_REPLACE",
            template="%(expressions)s"),
        output_field=models.TextField(),
        db_persist=True,
    )
    DocPlain = models.GeneratedField(
        expression=Func(
            Func(F("DocContent"),
                 function="REGEXP_REPLACE",
                 template="regexp_replace(COALESCE(%(expressions)s,''), "
                          "'<[^>]+>', ' ', 'g')"),
            function="REGEXP_REPLACE",
            template="regexp_replace(%(expressions)s, "
                     "'[[:space:]　\\u0085\\u00A0\\u00AD\\u180E\\u2007"
                     "\\u200B\\u200C\\u200D\\u202F\\u2060\\uFEFF]+', '', 'g')"),
        output_field=models.TextField(),
        db_persist=True,
    )

    class Meta:
        app_label = "native_poc"
        managed = True
        db_table = "doc"
        ordering = ["-id"]
        indexes = [
            Index(fields=["type", "DocData"], name="idx_doc_type_data"),
            Index(fields=["DocData"], name="idx_doc_data"),
            Index(fields=["Reporter"], name="idx_doc_reporter"),
            Index(fields=["gjdata"], name="idx_doc_gjdata"),
            Index(fields=["deleted_at"], name="idx_doc_deleted"),
            Index(fields=["pool", "id"], name="idx_doc_pool_id"),
        ]
        constraints = [
            CheckConstraint(condition=Q(ver__gte=1), name="ck_doc_ver"),
            CheckConstraint(condition=Q(pool__in=(0, 1)), name="ck_doc_pool"),
        ]


class Tag(models.Model):
    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=50, unique=True)
    color = models.CharField(max_length=7, default="#E5ECF9")
    kind = models.SmallIntegerField(default=3)

    class Meta:
        app_label = "native_poc"
        managed = True
        db_table = "tags"


class DocTag(models.Model):
    # Django 5.2：真正的复合主键，取代旧模型"取首列当主键、只读"的权宜写法
    pk = models.CompositePrimaryKey("doc", "tag")
    doc = models.ForeignKey(Doc, db_column="doc_id", on_delete=models.CASCADE,
                            related_name="+")
    tag = models.ForeignKey(Tag, db_column="tags_id", on_delete=models.CASCADE,
                            related_name="+")

    class Meta:
        app_label = "native_poc"
        managed = True
        db_table = "doc_tags"


class DocReporter(models.Model):
    pk = models.CompositePrimaryKey("doc", "user")
    doc = models.ForeignKey(Doc, db_column="doc_id", on_delete=models.CASCADE,
                            related_name="+")
    user = models.ForeignKey(OaUser, db_column="user_id",
                             on_delete=models.CASCADE, related_name="+")
    score = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)

    class Meta:
        app_label = "native_poc"
        managed = True
        db_table = "doc_reporters"


NATIVE = [OaUser, Doc, Tag, DocTag, DocReporter]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="保留 schema 供人工检查")
    args = ap.parse_args()

    with connection.cursor() as cur:
        cur.execute("DROP SCHEMA IF EXISTS %s CASCADE" % SCHEMA)
        cur.execute("CREATE SCHEMA %s" % SCHEMA)
        cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm SCHEMA %s" % SCHEMA)
        # pg_trgm 是库级对象：若此前已装在别的 schema，需要把它加进 search_path
        cur.execute(
            "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n "
            "ON n.oid=e.extnamespace WHERE e.extname='pg_trgm'")
        ext = cur.fetchone()[0]
        cur.execute("SET search_path TO %s, %s, public" % (SCHEMA, ext))

    # 1) 先 collect_sql 看 Django 会发什么 DDL（不执行）
    print("=== Django 生成的 DDL ===")
    with connection.schema_editor(collect_sql=True) as editor:
        for model in NATIVE:
            editor.create_model(model)
    for statement in editor.collected_sql:
        if statement.strip():
            print(statement.strip())

    # 2) 真建表
    with connection.schema_editor() as editor:
        for model in NATIVE:
            editor.create_model(model)

    # 3) ORM 读写：生成列、复合主键、外键都要真的可用
    print()
    print("=== ORM 验证 ===")
    Doc.objects.create(id=1, DocTitle="天气 稿件", DocContent="<p>今天 天气 晴</p>",
                       DocData=datetime(2026, 11, 5, 8, 0, 0))
    Doc.objects.create(id=2, DocTitle="交通", DocContent="<p>地铁 开通</p>")
    OaUser.objects.create(id=1, username="admin")
    Tag.objects.create(id=1, name="天气")
    DocTag.objects.create(doc_id=1, tag_id=1)
    DocReporter.objects.create(doc_id=1, user_id=1, score=9.5)

    d = Doc.objects.get(pk=1)
    print("DocPlain =", repr(d.DocPlain))
    print("DocTitlePlain =", repr(d.DocTitlePlain))
    print("DocTag 复合主键 =", tuple(DocTag.objects.values_list("doc_id", "tag_id")[0]))
    print("DocReporter 复合主键 =", tuple(
        DocReporter.objects.values_list("doc_id", "user_id")[0]))
    print("跨表取记者名 =", DocReporter.objects.select_related("user")
          .get(doc_id=1).user.username)
    print("生成列过滤 DocPlain__contains='天气' →",
          Doc.objects.filter(DocPlain__contains="天气").count(), "篇")
    print("时间往返 =", d.DocData.isoformat(),
          "（会话 TZ =", os.environ.get("TZ", "系统默认") + "）")

    # 4) FULLTEXT 的替代：模型没有 GIN 索引，必须 RunSQL
    with connection.cursor() as cur:
        cur.execute('CREATE INDEX idx_doc_plain_trgm ON %s.doc '
                    'USING gin ("DocPlain" gin_trgm_ops)' % SCHEMA)
        cur.execute("ANALYZE %s.doc" % SCHEMA)
        sql = ('EXPLAIN (ANALYZE, BUFFERS) SELECT id FROM {}.doc '
               'WHERE "DocPlain" LIKE %s').format(SCHEMA)
        cur.execute(sql, ["%晴%"])
        plan = "\n".join(r[0] for r in cur.fetchall())
    print()
    print("=== 检索索引（模型表达不了，RunSQL 建 GIN）===")
    print(plan)

    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_indexes WHERE schemaname=%s", [SCHEMA])
        print("schema 内索引数：", cur.fetchone()[0])
        if not args.keep:
            cur.execute("DROP SCHEMA %s CASCADE" % SCHEMA)
    print()
    print("结论：GeneratedField / CompositePrimaryKey / ForeignKey / CheckConstraint /")
    print("      Index 均可由模型表达；FULLTEXT、ICU 排序规则、序列起始值需 RunSQL。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
