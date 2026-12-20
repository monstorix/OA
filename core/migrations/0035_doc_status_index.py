"""为 doc.status 建索引（状态过滤查询：未审/通过/未通过）。"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0034_system_log"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="doc",
            index=models.Index(fields=["status"], name="idx_doc_status"),
        ),
    ]
