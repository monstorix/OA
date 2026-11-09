# Generated for reserve_policy on OutputTpl

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0007_output_tpl"),
    ]

    operations = [
        migrations.AddField(
            model_name="outputtpl",
            name="reserve_policy",
            field=models.CharField(default="keep", max_length=10),
        ),
    ]
