"""结构对账迁移：清理历史快照遗留列，补齐模型声明的约束与外键。

背景：0001 的已有表采用 `SeparateDatabaseAndState` + `CREATE TABLE IF NOT
EXISTS`，只登记模型状态而不校准既有表结构。从 MariaDB 快照恢复的 PG 库因此会：
- 残留模型已退役的 `doc.DocTitleTokens` / `doc.DocTokens` 与 `oauser.urole` / `sflk`；
- 缺少 `doc.ck_doc_ver` / `ck_doc_pool` 检查约束；
- 缺少 `doc_edit_locks` 指向 `doc` / `oauser` 的外键。

本迁移对空库（测试/新部署）为幂等 no-op，对历史快照库执行真实结构校准。
回滚只补回空列并移除本迁移新增的约束/外键；被删除的旧列数据不恢复
（MariaDB 归档与 dbport 快照保留原值）。
"""

from django.db import migrations


def reconcile(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    q = schema_editor.quote_name
    with connection.cursor() as cur:
        cur.execute(
            "ALTER TABLE %s DROP COLUMN IF EXISTS %s, DROP COLUMN IF EXISTS %s"
            % (q("doc"), q("DocTitleTokens"), q("DocTokens"))
        )
        cur.execute(
            "ALTER TABLE %s DROP COLUMN IF EXISTS %s, DROP COLUMN IF EXISTS %s"
            % (q("oauser"), q("urole"), q("sflk"))
        )

        # 旧锁表中的无主行只是失效心跳，清理后再建立外键。
        cur.execute(
            "DELETE FROM doc_edit_locks del "
            "WHERE NOT EXISTS (SELECT 1 FROM doc d WHERE d.id = del.doc_id) "
            "OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id = del.user_id)"
        )

        cur.execute("UPDATE doc SET ver = 1 WHERE ver IS NULL OR ver < 1")
        cur.execute("UPDATE doc SET pool = 0 WHERE pool IS NULL OR pool NOT IN (0, 1)")
        cur.execute(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint "
            "WHERE conname = 'ck_doc_ver' AND conrelid = 'doc'::regclass) THEN "
            "ALTER TABLE doc ADD CONSTRAINT ck_doc_ver CHECK (ver >= 1); "
            "END IF; END $$;"
        )
        cur.execute(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint "
            "WHERE conname = 'ck_doc_pool' AND conrelid = 'doc'::regclass) THEN "
            "ALTER TABLE doc ADD CONSTRAINT ck_doc_pool CHECK (pool IN (0, 1)); "
            "END IF; END $$;"
        )
        for constraint, column, target in (
            ("fk_lock_doc", "doc_id", "doc"),
            ("fk_lock_user", "user_id", "oauser"),
        ):
            cur.execute(
                "DO $$ BEGIN "
                "IF NOT EXISTS (SELECT 1 FROM pg_constraint "
                "WHERE conname = %s AND conrelid = 'doc_edit_locks'::regclass) THEN "
                "ALTER TABLE doc_edit_locks ADD CONSTRAINT %s FOREIGN KEY (%s) "
                "REFERENCES %s(id) ON DELETE CASCADE; "
                "END IF; END $$;"
                % (
                    _literal(constraint),
                    q(constraint),
                    q(column),
                    q(target),
                )
            )


def unreconcile(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    q = schema_editor.quote_name
    with connection.cursor() as cur:
        for constraint in ("fk_lock_doc", "fk_lock_user"):
            cur.execute(
                "ALTER TABLE %s DROP CONSTRAINT IF EXISTS %s"
                % (q("doc_edit_locks"), q(constraint))
            )
        for constraint in ("ck_doc_ver", "ck_doc_pool"):
            cur.execute(
                "ALTER TABLE %s DROP CONSTRAINT IF EXISTS %s"
                % (q("doc"), q(constraint))
            )
        cur.execute(
            "ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s text NULL, "
            "ADD COLUMN IF NOT EXISTS %s text NULL"
            % (q("doc"), q("DocTitleTokens"), q("DocTokens"))
        )
        cur.execute(
            "ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s varchar(20) NULL, "
            "ADD COLUMN IF NOT EXISTS %s boolean NULL"
            % (q("oauser"), q("urole"), q("sflk"))
        )


def _literal(value: str) -> str:
    """SQL 字符串字面量（固定内部常量，不来自用户输入）。"""
    return "'" + value.replace("'", "''") + "'"


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0021_tag_rule_targets"),
    ]

    operations = [
        migrations.RunPython(reconcile, unreconcile),
    ]
