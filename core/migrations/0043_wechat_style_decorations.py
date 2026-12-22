from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0042_wechat_theme_components"),
    ]

    operations = [
        migrations.AddField(
            model_name="wechatstyle",
            name="decorations",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
