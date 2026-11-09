"""拆除旧网页版式：删除串联单/审播单自制模板表与串联单的模板引用。"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0011_formtype_title_prefix"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="rundown",
            name="tpl_id",
        ),
        migrations.DeleteModel(
            name="RundownTpl",
        ),
        migrations.DeleteModel(
            name="DocformTpl",
        ),
    ]
