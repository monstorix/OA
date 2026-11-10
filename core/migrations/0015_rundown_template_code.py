"""串联单与栏目字典绑定模板方案（FormType.code）。"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0014_outputtpl_source_file"),
    ]

    operations = [
        migrations.AddField(
            model_name="rundown",
            name="template_code",
            field=models.CharField(blank=True, db_index=True, default="", max_length=20),
        ),
        migrations.AddField(
            model_name="rundowncol",
            name="template_code",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
    ]
