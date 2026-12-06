"""阶段二：编辑锁按标签页维度拆分，修复同用户多标签互踢。"""

from django.db import migrations, models
import django.db.models.deletion

import core.fields


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0017_phase1_auth_and_row_version"),
    ]

    operations = [
        migrations.CreateModel(
            name="DocEditTabLock",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("tab_key", models.CharField(max_length=64)),
                ("user_name", models.CharField(default="", max_length=20)),
                ("hb_time", core.fields.NaiveDateTimeField()),
                (
                    "doc",
                    models.ForeignKey(
                        db_column="doc_id",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="core.doc",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        db_column="user_id",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="core.oauser",
                    ),
                ),
            ],
            options={
                "db_table": "doc_edit_tab_locks",
                "managed": True,
                "indexes": [
                    models.Index(fields=["doc_id"], name="idx_tablock_doc"),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("doc", "user", "tab_key"),
                        name="uniq_lock_doc_user_tab",
                    ),
                ],
            },
        ),
    ]
