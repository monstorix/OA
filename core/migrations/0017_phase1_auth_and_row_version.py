"""阶段一：原生会话版本、服务端登录限流、协作行版本与修订唯一约束。"""

from django.db import migrations, models
from django.db.models import Count, F

import core.fields


def backfill_row_ver(apps, schema_editor):
    """已有文档的行版本从正文版号起步，兼容尚未提交 rowVer 的旧页面。"""
    Doc = apps.get_model("core", "Doc")
    Doc.objects.update(row_ver=F("ver"))


def dedupe_revisions(apps, schema_editor):
    """加唯一约束前清理历史重复 (doc_id, ver)，保留最早一条。"""
    DocRevision = apps.get_model("core", "DocRevision")
    duplicates = (
        DocRevision.objects.values("doc_id", "ver")
        .annotate(total=Count("id"))
        .filter(total__gt=1)
    )
    for row in duplicates.iterator():
        ids = list(
            DocRevision.objects.filter(doc_id=row["doc_id"], ver=row["ver"])
            .order_by("id")
            .values_list("id", flat=True)
        )
        if len(ids) > 1:
            DocRevision.objects.filter(id__in=ids[1:]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0016_api_token_policy"),
    ]

    operations = [
        migrations.AddField(
            model_name="oauser",
            name="session_version",
            field=models.IntegerField(db_default=0, default=0),
        ),
        migrations.AddField(
            model_name="doc",
            name="row_ver",
            field=models.IntegerField(db_default=1, default=1),
        ),
        migrations.RunPython(backfill_row_ver, migrations.RunPython.noop),
        migrations.CreateModel(
            name="LoginAttempt",
            fields=[
                ("key", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("fails", models.IntegerField(db_default=0, default=0)),
                ("locked_until", core.fields.NaiveDateTimeField(blank=True, null=True)),
                ("updated_at", core.fields.NaiveDateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "login_attempts",
                "managed": True,
            },
        ),
        migrations.RunPython(dedupe_revisions, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="docrevision",
            constraint=models.UniqueConstraint(
                fields=("doc_id", "ver"), name="uniq_doc_revision_ver"
            ),
        ),
    ]
