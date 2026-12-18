"""P3 第四阶段：Doc 展示字段收敛为 Django 风格命名。

物理列名保持不变（通过 db_column 映射），因此本迁移只同步模型状态，
不执行任何物理 DDL，可无损回滚。
"""

from __future__ import annotations

import core.fields
from django.db import migrations, models
from django.db.models import F, Func


def _strip_spaces(expr):
    return Func(
        Func(
            expr,
            function="REGEXP_REPLACE",
            template="regexp_replace(COALESCE(%(expressions)s,''), "
                     "'[[:space:]　]+', '')",
        ),
        function="REGEXP_REPLACE",
        template="%(expressions)s",
    )


DOC_PLAIN = Func(
    Func(
        F("content"),
        function="REGEXP_REPLACE",
        template="regexp_replace(COALESCE(%(expressions)s,''), '<[^>]+>', ' ')",
    ),
    function="REGEXP_REPLACE",
    template="regexp_replace(%(expressions)s, '[[:space:]　]+', '')",
)

TITLE_PLAIN = _strip_spaces(F("title"))


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0026_doc_platform_fk"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.RemoveIndex(
                    model_name="doc",
                    name="idx_doc_type_data",
                ),
                migrations.RemoveIndex(
                    model_name="doc",
                    name="idx_doc_data",
                ),
                migrations.RemoveIndex(
                    model_name="doc",
                    name="idx_doc_gjdata",
                ),
                migrations.RemoveField(model_name="doc", name="DocTitle"),
                migrations.RemoveField(model_name="doc", name="DocData"),
                migrations.RemoveField(model_name="doc", name="DocContent"),
                migrations.RemoveField(model_name="doc", name="gjdata"),
                migrations.RemoveField(model_name="doc", name="DocPlain"),
                migrations.RemoveField(model_name="doc", name="DocTitlePlain"),
                migrations.AddField(
                    model_name="doc",
                    name="title",
                    field=models.TextField(
                        blank=True, db_column="DocTitle", null=True,
                    ),
                ),
                migrations.AddField(
                    model_name="doc",
                    name="submitted_at",
                    field=core.fields.NaiveDateTimeField(
                        blank=True, db_column="DocData", null=True,
                    ),
                ),
                migrations.AddField(
                    model_name="doc",
                    name="content",
                    field=models.TextField(
                        blank=True, db_column="DocContent", null=True,
                    ),
                ),
                migrations.AddField(
                    model_name="doc",
                    name="play_at",
                    field=core.fields.NaiveDateTimeField(
                        blank=True, db_column="gjdata", null=True,
                    ),
                ),
                migrations.AddField(
                    model_name="doc",
                    name="plain",
                    field=models.GeneratedField(
                        db_column="DocPlain",
                        db_persist=True,
                        expression=DOC_PLAIN,
                        output_field=models.TextField(),
                    ),
                ),
                migrations.AddField(
                    model_name="doc",
                    name="title_plain",
                    field=models.GeneratedField(
                        db_column="DocTitlePlain",
                        db_persist=True,
                        expression=TITLE_PLAIN,
                        output_field=models.TextField(),
                    ),
                ),
                migrations.AddIndex(
                    model_name="doc",
                    index=models.Index(
                        fields=["platform", "submitted_at"],
                        name="idx_doc_type_data",
                    ),
                ),
                migrations.AddIndex(
                    model_name="doc",
                    index=models.Index(
                        fields=["submitted_at"], name="idx_doc_data",
                    ),
                ),
                migrations.AddIndex(
                    model_name="doc",
                    index=models.Index(
                        fields=["play_at"], name="idx_doc_gjdata",
                    ),
                ),
            ],
        ),
    ]
