"""表单类型注册表：可维护的「数据源 + 模板集合」定义。

内置三类沿用旧 kind 作为 code，确保既有 OutputTpl 行与 URL 无需迁移。
"""

from django.db import migrations, models


SEED = (
    {
        "code": "rundown",
        "name": "串联单",
        "source": "rundown",
        "sortno": 0,
        "icon": "bi-list-ol",
        "remark": "播出串联单；绑定串联单数据",
    },
    {
        "code": "docform",
        "name": "稿件集合（审播单）",
        "source": "docform",
        "sortno": 1,
        "icon": "bi-clipboard-check",
        "remark": "供手签的稿件集合；绑定稿件集合数据",
    },
    {
        "code": "doc",
        "name": "稿件",
        "source": "doc",
        "sortno": 2,
        "icon": "bi-file-earmark-text",
        "remark": "单篇稿件打印；绑定单篇稿件数据",
    },
)


def seed(apps, schema_editor):
    FormType = apps.get_model("core", "FormType")
    for row in SEED:
        FormType.objects.update_or_create(code=row["code"], defaults=row)


def unseed(apps, schema_editor):
    FormType = apps.get_model("core", "FormType")
    FormType.objects.filter(code__in=[row["code"] for row in SEED]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0008_output_tpl_reserve_policy"),
    ]

    operations = [
        migrations.CreateModel(
            name="FormType",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=20, unique=True)),
                ("name", models.CharField(max_length=50)),
                ("source", models.CharField(default="rundown", max_length=20)),
                ("icon", models.CharField(default="bi-file-earmark-text", max_length=40)),
                ("sortno", models.IntegerField(default=0)),
                ("enabled", models.BooleanField(default=True)),
                ("remark", models.CharField(default="", max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "db_table": "form_type",
                "ordering": ["sortno", "id"],
                "managed": True,
            },
        ),
        migrations.RunPython(seed, unseed),
    ]
