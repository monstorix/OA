"""表单类型增加标题前缀：替代旧网页模板的 titleprefix。"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0010_static_token"),
    ]

    operations = [
        migrations.AddField(
            model_name="formtype",
            name="title_prefix",
            field=models.CharField(default="{type}{col}", max_length=60),
        ),
    ]
