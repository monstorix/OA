"""全局静态填充令牌：用户自定义的键值对，所有表单类型模板可用。"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0009_form_type"),
    ]

    operations = [
        migrations.CreateModel(
            name="StaticToken",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=30, unique=True)),
                ("label", models.CharField(default="", max_length=50)),
                ("value", models.CharField(default="", max_length=255)),
                ("enabled", models.BooleanField(default=True)),
                ("sortno", models.IntegerField(default=0)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "static_token",
                "ordering": ["sortno", "key"],
                "managed": True,
            },
        ),
    ]
