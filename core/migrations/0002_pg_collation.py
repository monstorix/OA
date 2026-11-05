"""PostgreSQL 大小写兼容：对齐 MariaDB 的 `*_ci` 语义。

MariaDB 的 `utf8mb4_unicode_ci` 让 `'Admin' = 'admin'`、`News = news` 成立；
PG 默认 `C.UTF-8` 区分大小写。这里用 ICU `level1`（不区分大小写、重音）
给登录名、标签名、设置键、栏目名和检索用纯文本列建立统一 collation。

MariaDB 迁移上执行本迁移是 no-op；PG 空库/已有库都会执行一次。
"""

from django.db import migrations


def _pg_collation(apps, schema_editor) -> None:
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "CREATE COLLATION IF NOT EXISTS oa_ci "
        "(provider = icu, locale = 'und-u-ks-level1', deterministic = false)"
    )
    # 列类型必须与模型一致；text/varchar 仅追加 COLLATE，不改变长度。
    columns = (
        ("oauser", "username", "varchar(20)"),
        ("tags", "name", "varchar(50)"),
        ("site_settings", "setting_key", "varchar(50)"),
        ("rundown_col", "name", "varchar(50)"),
        ("doc", "DocTitlePlain", "text"),
        ("doc", "DocPlain", "text"),
    )
    for table, column, sql_type in columns:
        schema_editor.execute(
            'ALTER TABLE "%s" ALTER COLUMN "%s" TYPE %s COLLATE oa_ci'
            % (table, column, sql_type)
        )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(_pg_collation, migrations.RunPython.noop),
    ]
