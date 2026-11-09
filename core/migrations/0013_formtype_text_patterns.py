"""表单类型增加复制节目单的纯文本模板（原 RundownTpl 的 txthead/txtitem）。"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0012_remove_legacy_web_templates"),
    ]

    operations = [
        migrations.AddField(
            model_name="formtype",
            name="text_head",
            field=models.CharField(
                default="{sitename}{colname}（{date}），时长{duration}，节目单如下。",
                max_length=200,
            ),
        ),
        migrations.AddField(
            model_name="formtype",
            name="text_item",
            field=models.CharField(default="{seq}. {title}", max_length=120),
        ),
    ]
