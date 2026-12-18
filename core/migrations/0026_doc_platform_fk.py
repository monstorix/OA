"""P3 第三阶段：doc.type 收敛为指向 Platform 的真实 ForeignKey。

- 物理列沿用历史列名 ``type``，通过 ``to_field="legacy_type"`` 指向平台表，
  既满足数据库级参照完整性，也保留既有整数取值、索引与对外 API 兼容；
- 迁移前把空值与悬空取值收敛到默认平台（优先 legacy_type=0）；
- 反向迁移只移除外键约束，保留已归一化的整数数据。
"""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


def _add_fk(cur) -> None:
    cur.execute(
        "SELECT 1 FROM pg_constraint WHERE conname='fk_doc_platform' "
        "AND conrelid='doc'::regclass"
    )
    if cur.fetchone():
        return
    cur.execute(
        'ALTER TABLE "doc" ADD CONSTRAINT "fk_doc_platform" '
        'FOREIGN KEY ("type") REFERENCES "platforms"("legacy_type")'
    )


def _default_legacy(cur):
    cur.execute('SELECT legacy_type FROM "platforms" WHERE legacy_type = 0')
    row = cur.fetchone()
    if row is not None:
        return int(row[0])
    cur.execute(
        'SELECT legacy_type FROM "platforms" '
        'ORDER BY is_default DESC, sortno, legacy_type LIMIT 1'
    )
    row = cur.fetchone()
    return int(row[0]) if row is not None else None


def link_doc_platform(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        fallback = _default_legacy(cur)
        if fallback is not None:
            cur.execute(
                'UPDATE "doc" SET "type" = %s '
                'WHERE "type" IS NULL OR NOT EXISTS '
                '(SELECT 1 FROM "platforms" p WHERE p.legacy_type = "doc"."type")',
                [fallback],
            )
        _add_fk(cur)


def unlink_doc_platform(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        cur.execute('ALTER TABLE "doc" DROP CONSTRAINT IF EXISTS "fk_doc_platform"')


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0025_doc_relations_fk"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(link_doc_platform, unlink_doc_platform),
            ],
            state_operations=[
                migrations.RemoveIndex(
                    model_name="doc",
                    name="idx_doc_type_data",
                ),
                migrations.RemoveField(
                    model_name="doc",
                    name="type",
                ),
                migrations.AddField(
                    model_name="doc",
                    name="platform",
                    field=models.ForeignKey(
                        blank=True,
                        db_column="type",
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="docs",
                        to="core.platform",
                        to_field="legacy_type",
                    ),
                ),
                migrations.AddIndex(
                    model_name="doc",
                    index=models.Index(
                        fields=["platform", "DocData"], name="idx_doc_type_data",
                    ),
                ),
            ],
        ),
    ]
