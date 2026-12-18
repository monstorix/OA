"""生成列收敛：DocPlain / DocTitlePlain 改为 PostgreSQL 真实 GENERATED STORED 列。

历史 0001 为了兼容 `dbport restore --copy-generated` 用普通列 + BEFORE 触发器维护；
本迁移把触发器实现统一收口为数据库生成列（模型已声明 GeneratedField），并重建
检索用 `pg_trgm` 表达式索引。反向迁移会保留当前值并恢复普通列 + 触发器实现。
"""

from __future__ import annotations

from django.db import migrations

PLAIN_EXPR = (
    "regexp_replace(regexp_replace(COALESCE(\"DocContent\", ''), "
    "'<[^>]+>'::text, ' '::text, 'g'::text), "
    "'[[:space:]　]+'::text, ''::text, 'g'::text)"
)
TITLE_EXPR = (
    "regexp_replace(COALESCE(\"DocTitle\", ''), "
    "'[[:space:]　]+'::text, ''::text, 'g'::text)"
)
TRGM_INDEXES = (
    ("idx_doc_plain_trgm", "DocPlain"),
    ("idx_doc_title_trgm", "DocTitlePlain"),
)
OLD_INDEXES = (
    "idx_doc_trgm_DocPlain",
    "idx_doc_trgm_DocTitlePlain",
)


def _states(cur) -> dict[str, str]:
    cur.execute(
        "SELECT column_name, is_generated FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'doc' "
        "AND column_name IN ('DocPlain', 'DocTitlePlain')"
    )
    return {str(row[0]): str(row[1]) for row in cur.fetchall()}


def _opclass(cur) -> str:
    cur.execute(
        "SELECT n.nspname, o.opcname FROM pg_opclass o "
        "JOIN pg_namespace n ON n.oid = o.opcnamespace "
        "WHERE o.opcname = 'gin_trgm_ops' "
        "AND o.opcmethod = (SELECT oid FROM pg_am WHERE amname = 'gin') "
        "AND has_schema_privilege(n.oid, 'USAGE') "
        "ORDER BY n.nspname <> 'pg_catalog' LIMIT 1"
    )
    row = cur.fetchone()
    if not row:
        return ""
    return '"%s"."%s"' % (str(row[0]).replace('"', '""'),
                           str(row[1]).replace('"', '""'))


def _has_trgm(cur) -> bool:
    cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
    return cur.fetchone() is not None


def _create_trgm_indexes(cur) -> None:
    if not _has_trgm(cur):
        return
    opclass = _opclass(cur)
    if not opclass:
        return
    for name, column in TRGM_INDEXES:
        cur.execute(
            'CREATE INDEX IF NOT EXISTS "%s" ON "doc" USING gin '
            '((LOWER("%s" COLLATE "C")) %s)' % (name, column, opclass)
        )


def _drop_search_indexes(cur) -> None:
    for name, _column in TRGM_INDEXES:
        cur.execute('DROP INDEX IF EXISTS "%s"' % name)
    for name in OLD_INDEXES:
        cur.execute('DROP INDEX IF EXISTS "%s"' % name)


def to_generated(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        states = _states(cur)
        if states.get("DocPlain") == "ALWAYS" and states.get("DocTitlePlain") == "ALWAYS":
            cur.execute('DROP TRIGGER IF EXISTS trg_oa_doc_plain ON "doc"')
            _create_trgm_indexes(cur)
            return
        _drop_search_indexes(cur)
        cur.execute('DROP TRIGGER IF EXISTS trg_oa_doc_plain ON "doc"')
        if states.get("DocPlain") != "ALWAYS":
            cur.execute('ALTER TABLE "doc" DROP COLUMN IF EXISTS "DocPlain" CASCADE')
            cur.execute(
                'ALTER TABLE "doc" ADD COLUMN "DocPlain" text '
                'GENERATED ALWAYS AS (%s) STORED' % PLAIN_EXPR
            )
        if states.get("DocTitlePlain") != "ALWAYS":
            cur.execute('ALTER TABLE "doc" DROP COLUMN IF EXISTS "DocTitlePlain" CASCADE')
            cur.execute(
                'ALTER TABLE "doc" ADD COLUMN "DocTitlePlain" text '
                'GENERATED ALWAYS AS (%s) STORED' % TITLE_EXPR
            )
        cur.execute('DROP FUNCTION IF EXISTS oa_doc_plain_trigger()')
        _create_trgm_indexes(cur)


TRIGGER_FUNCTION_SQL = r"""CREATE OR REPLACE FUNCTION oa_doc_plain_trigger() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT'
     AND (NEW."DocPlain" IS NOT NULL OR NEW."DocTitlePlain" IS NOT NULL) THEN
    RETURN NEW;
  END IF;
  IF TG_OP = 'UPDATE'
     AND NEW."DocContent" IS NOT DISTINCT FROM OLD."DocContent"
     AND NEW."DocTitle" IS NOT DISTINCT FROM OLD."DocTitle" THEN
    RETURN NEW;
  END IF;
  NEW."DocPlain" := regexp_replace(
      regexp_replace(COALESCE(NEW."DocContent", ''), '<[^>]+>', ' ', 'g'),
      '[[:space:]　\u0085\u00A0\u00AD\u180E\u2007\u200B\u200C\u200D\u202F\u2060\uFEFF]+',
      '', 'g');
  NEW."DocTitlePlain" := regexp_replace(
      COALESCE(NEW."DocTitle", ''),
      '[[:space:]　\u0085\u00A0\u00AD\u180E\u2007\u200B\u200C\u200D\u202F\u2060\uFEFF]+',
      '', 'g');
  RETURN NEW;
END
$$"""


def to_plain_columns(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        states = _states(cur)
        if states.get("DocPlain") == "ALWAYS":
            cur.execute('ALTER TABLE "doc" ADD COLUMN IF NOT EXISTS "_DocPlain_tmp" text')
            cur.execute('UPDATE "doc" SET "_DocPlain_tmp" = "DocPlain"')
        if states.get("DocTitlePlain") == "ALWAYS":
            cur.execute('ALTER TABLE "doc" ADD COLUMN IF NOT EXISTS "_DocTitlePlain_tmp" text')
            cur.execute('UPDATE "doc" SET "_DocTitlePlain_tmp" = "DocTitlePlain"')
        _drop_search_indexes(cur)
        if states.get("DocPlain") == "ALWAYS":
            cur.execute('ALTER TABLE "doc" DROP COLUMN "DocPlain" CASCADE')
            cur.execute(
                'ALTER TABLE "doc" RENAME COLUMN "_DocPlain_tmp" TO "DocPlain"'
            )
        if states.get("DocTitlePlain") == "ALWAYS":
            cur.execute('ALTER TABLE "doc" DROP COLUMN "DocTitlePlain" CASCADE')
            cur.execute(
                'ALTER TABLE "doc" RENAME COLUMN "_DocTitlePlain_tmp" TO "DocTitlePlain"'
            )
        cur.execute(TRIGGER_FUNCTION_SQL)
        cur.execute('DROP TRIGGER IF EXISTS trg_oa_doc_plain ON "doc"')
        cur.execute(
            "CREATE TRIGGER trg_oa_doc_plain BEFORE INSERT OR UPDATE ON doc "
            "FOR EACH ROW EXECUTE FUNCTION oa_doc_plain_trigger()"
        )
        _create_trgm_indexes(cur)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0028_platform_code_fk"),
    ]

    operations = [
        migrations.RunPython(to_generated, to_plain_columns),
    ]
