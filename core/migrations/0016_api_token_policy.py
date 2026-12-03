"""API Token 行级可见范围、创建人/更新时间和授权审计。"""

from django.db import migrations, models


def backfill(apps, schema_editor):
    ApiToken = apps.get_model("core", "ApiToken")
    for row in ApiToken.objects.all():
        scopes = [s for s in (row.scopes or "").split(",") if s]
        # 旧 token 的 include_deleted=1 一直可用；拆成独立 scope 后补授权，
        # 避免升级后字幕工具的删除同步突然 403。
        if ("docs.read" in scopes or "docs.text" in scopes) and "docs.deleted.read" not in scopes:
            scopes.append("docs.deleted.read")
        row.scopes = ",".join(scopes)
        row.data_scope = {
            "version": 1,
            "docs": {"mode": "all"},
            "rundowns": {"mode": "all"},
        }
        row.save(update_fields=["scopes", "data_scope"])


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0015_rundown_template_code"),
    ]

    operations = [
        migrations.AlterField(
            model_name="apitoken",
            name="scopes",
            field=models.CharField(default="docs.read", max_length=255),
        ),
        migrations.AddField(
            model_name="apitoken",
            name="data_scope",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="apitoken",
            name="created_by",
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="apitoken",
            name="updated_at",
            field=models.DateTimeField(auto_now=True, blank=True, null=True),
        ),
        migrations.CreateModel(
            name="ApiTokenAudit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("token_id", models.IntegerField(db_index=True)),
                ("actor_id", models.IntegerField(blank=True, null=True)),
                ("actor_name", models.CharField(default="", max_length=50)),
                ("action", models.CharField(max_length=20)),
                ("before_json", models.JSONField(blank=True, default=dict)),
                ("after_json", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "db_table": "api_token_audit",
                "managed": True,
                "ordering": ["-id"],
            },
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
