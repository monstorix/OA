"""归类规则表：平台与标签的确定性匹配配置。"""

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0018_doc_edit_tab_lock"),
    ]

    operations = [
        migrations.CreateModel(
            name="TagRule",
            fields=[
                ("id", models.AutoField(primary_key=True, serialize=False)),
                (
                    "target_kind",
                    models.CharField(
                        choices=[("platform", "平台"), ("tag", "标签")],
                        default="tag",
                        max_length=10,
                    ),
                ),
                ("platform_value", models.IntegerField(blank=True, null=True)),
                ("enabled", models.BooleanField(default=True)),
                ("priority", models.IntegerField(default=0)),
                ("keywords", models.TextField(blank=True, default="")),
                ("exclude_keywords", models.TextField(blank=True, default="")),
                (
                    "keyword_scope",
                    models.CharField(
                        choices=[
                            ("both", "标题和正文"),
                            ("title", "仅标题"),
                            ("content", "仅正文"),
                        ],
                        default="both",
                        max_length=10,
                    ),
                ),
                (
                    "keyword_mode",
                    models.CharField(
                        choices=[("any", "任一条件满足"), ("all", "全部条件满足")],
                        default="any",
                        max_length=10,
                    ),
                ),
                ("min_keyword_hits", models.PositiveSmallIntegerField(default=1)),
                ("min_sync", models.PositiveSmallIntegerField(default=0)),
                ("min_scene", models.PositiveSmallIntegerField(default=0)),
                ("min_lead", models.PositiveSmallIntegerField(default=0)),
                (
                    "signal_mode",
                    models.CharField(
                        choices=[("any", "任一条件满足"), ("all", "全部条件满足")],
                        default="all",
                        max_length=10,
                    ),
                ),
                (
                    "condition_mode",
                    models.CharField(
                        choices=[("any", "任一条件满足"), ("all", "全部条件满足")],
                        default="all",
                        max_length=10,
                    ),
                ),
                ("auto_fill", models.BooleanField(default=True)),
                ("note", models.CharField(blank=True, default="", max_length=120)),
                (
                    "tag",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="classify_rules",
                        to="core.tag",
                    ),
                ),
            ],
            options={
                "db_table": "tag_rules",
                "managed": True,
                "ordering": ["-priority", "id"],
                "indexes": [
                    models.Index(
                        fields=["target_kind", "enabled"], name="idx_tag_rule_target",
                    ),
                ],
            },
        ),
    ]
