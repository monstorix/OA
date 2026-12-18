"""P3 第二阶段：doc 主表关系字段改为真实 ForeignKey。

- `Reporter` -> `reporter`（列 `reporter_id`）
- `modder` -> `modifier`（列 `modifier_id`）
- `deleted_by` -> `deleted_by` ForeignKey（列 `deleted_by_id`）
- 清理指向 0 / 不存在用户的旧值后加外键；保留既有索引 `idx_doc_reporter`。
"""

from __future__ import annotations

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def _add_fk(cur, name: str, column: str) -> None:
    cur.execute(
        "SELECT 1 FROM pg_constraint WHERE conname=%s AND conrelid='doc'::regclass",
        [name],
    )
    if cur.fetchone():
        return
    cur.execute(
        'ALTER TABLE "doc" ADD CONSTRAINT "%s" FOREIGN KEY ("%s") '
        'REFERENCES "users"("id") ON DELETE SET NULL' % (name, column)
    )


def link_doc_users(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        cur.execute(
            'UPDATE "doc" SET "Reporter" = NULL WHERE "Reporter" IS NOT NULL '
            'AND ("Reporter" = 0 OR NOT EXISTS '
            '(SELECT 1 FROM "users" u WHERE u.id = "doc"."Reporter"))'
        )
        cur.execute(
            'UPDATE "doc" SET "modder" = NULL WHERE "modder" IS NOT NULL '
            'AND ("modder" = 0 OR NOT EXISTS '
            '(SELECT 1 FROM "users" u WHERE u.id = "doc"."modder"))'
        )
        cur.execute(
            'UPDATE "doc" SET "deleted_by" = NULL WHERE "deleted_by" IS NOT NULL '
            'AND ("deleted_by" = 0 OR NOT EXISTS '
            '(SELECT 1 FROM "users" u WHERE u.id = "doc"."deleted_by"))'
        )
        cur.execute('ALTER TABLE "doc" RENAME COLUMN "Reporter" TO "reporter_id"')
        cur.execute('ALTER TABLE "doc" RENAME COLUMN "modder" TO "modifier_id"')
        cur.execute('ALTER TABLE "doc" RENAME COLUMN "deleted_by" TO "deleted_by_id"')
        _add_fk(cur, "fk_doc_reporter", "reporter_id")
        _add_fk(cur, "fk_doc_modifier", "modifier_id")
        _add_fk(cur, "fk_doc_deleted_by", "deleted_by_id")


def unlink_doc_users(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        for name in ("fk_doc_reporter", "fk_doc_modifier", "fk_doc_deleted_by"):
            cur.execute('ALTER TABLE "doc" DROP CONSTRAINT IF EXISTS "%s"' % name)
        cur.execute('ALTER TABLE "doc" RENAME COLUMN "reporter_id" TO "Reporter"')
        cur.execute('ALTER TABLE "doc" RENAME COLUMN "modifier_id" TO "modder"')
        cur.execute('ALTER TABLE "doc" RENAME COLUMN "deleted_by_id" TO "deleted_by"')


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0024_link_related_tables"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(link_doc_users, unlink_doc_users),
            ],
            state_operations=[
                migrations.RemoveIndex(
                    model_name="doc",
                    name="idx_doc_reporter",
                ),
                migrations.RemoveField(
                    model_name="doc",
                    name="Reporter",
                ),
                migrations.RemoveField(
                    model_name="doc",
                    name="modder",
                ),
                migrations.AddField(
                    model_name="doc",
                    name="modifier",
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="modified_docs",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                migrations.AlterField(
                    model_name="doc",
                    name="deleted_by",
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                migrations.AddIndex(
                    model_name="doc",
                    index=models.Index(fields=["reporter"], name="idx_doc_reporter"),
                ),
                migrations.AddField(
                    model_name="doc",
                    name="reporter",
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="reported_docs",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
    ]
