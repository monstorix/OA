"""删除 MariaDB 时代的 bigram 检索列（仅 PostgreSQL 执行）。

`DocTitleTokens` / `DocTokens` 是旧库没有中文分词器时的权宜方案：保存时把
标题/正文编码成单字与双字词元，检索时用 `MATCH ... AGAINST` 预筛。切 PG 后
检索改走 `DocPlain` / `DocTitlePlain` 生成列 + `0003` 的 trgm 表达式索引，
两列已不再读写；MariaDB 只作冷归档，保留其原样。

- 数据库操作：PG 上 `DROP COLUMN IF EXISTS`；MariaDB 上直接跳过，避免破坏归档库。
- 状态操作：`RemoveField`，使模型与迁移状态一致（`makemigrations --check` 干净）。
- 回滚：补回两个 `text NULL` 列；词元数据不恢复（可由旧代码重算或从归档库取）。
"""

from django.db import migrations


def drop_columns(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    q = schema_editor.quote_name
    with schema_editor.connection.cursor() as cur:
        cur.execute(
            "ALTER TABLE %s DROP COLUMN IF EXISTS %s, DROP COLUMN IF EXISTS %s"
            % (q("doc"), q("DocTitleTokens"), q("DocTokens"))
        )


def restore_columns(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    q = schema_editor.quote_name
    with schema_editor.connection.cursor() as cur:
        cur.execute(
            "ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s text NULL, "
            "ADD COLUMN IF NOT EXISTS %s text NULL"
            % (q("doc"), q("DocTitleTokens"), q("DocTokens"))
        )


class Migration(migrations.Migration):
    dependencies = [("core", "0003_pg_trgm_index")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(drop_columns, restore_columns),
            ],
            state_operations=[
                migrations.RemoveField(model_name="doc", name="DocTitleTokens"),
                migrations.RemoveField(model_name="doc", name="DocTokens"),
            ],
        ),
    ]
