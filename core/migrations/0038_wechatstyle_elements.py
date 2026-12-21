from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0037_wechatstyle_markers"),
    ]

    operations = [
        migrations.AddField(
            model_name="wechatstyle",
            name="elements",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
