"""平台标签表：字符串编码主键，承接原 site_settings 的平台名/配色配置。"""

import re

from django.db import migrations, models
import django.db.models.deletion

PLATFORM_KEYS = (
    "tag_platform_0_name",
    "tag_platform_0_color",
    "tag_platform_1_name",
    "tag_platform_1_color",
)
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{1,6}$")


def _clean_color(raw: str | None, fallback: str) -> str:
    value = (raw or "").strip()
    return value if _COLOR_RE.match(value) else fallback


def seed_platforms(apps, schema_editor):
    Platform = apps.get_model("core", "Platform")
    SiteSetting = apps.get_model("core", "SiteSetting")
    overrides = {
        key: (value or "").strip()
        for key, value in SiteSetting.objects.filter(
            setting_key__in=PLATFORM_KEYS
        ).values_list("setting_key", "setting_value")
    }
    name0 = (overrides.get("tag_platform_0_name") or "标准")[:20] or "标准"
    name1 = (overrides.get("tag_platform_1_name") or "新媒")[:20] or "新媒"
    builtins = [
        {
            "code": "standard",
            "name": name0,
            "color": _clean_color(overrides.get("tag_platform_0_color"), "#D6EAF8"),
            "icon": "bi-tv",
            "sortno": 0,
            "enabled": True,
            "is_default": True,
            "legacy_type": 0,
            "doctype_label": "标准稿件",
            "scorable": True,
        },
        {
            "code": "newmedia",
            "name": name1,
            "color": _clean_color(overrides.get("tag_platform_1_color"), "#FCF3CF"),
            "icon": "bi-phone",
            "sortno": 1,
            "enabled": True,
            "is_default": False,
            "legacy_type": 1,
            "doctype_label": "新媒体稿件",
            "scorable": False,
        },
    ]
    for item in builtins:
        Platform.objects.update_or_create(code=item["code"], defaults=item)
    SiteSetting.objects.filter(setting_key__in=PLATFORM_KEYS).delete()


def migrate_rule_platforms(apps, schema_editor):
    TagRule = apps.get_model("core", "TagRule")
    for legacy, code in ((0, "standard"), (1, "newmedia")):
        TagRule.objects.filter(
            target_kind="platform", platform_value=legacy
        ).update(platform_id=code)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0019_tag_rule"),
    ]

    operations = [
        migrations.CreateModel(
            name="Platform",
            fields=[
                ("code", models.CharField(max_length=32, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=20)),
                ("color", models.CharField(default="#E5ECF9", max_length=7)),
                ("icon", models.CharField(default="bi-tv", max_length=40)),
                ("sortno", models.IntegerField(default=0)),
                ("enabled", models.BooleanField(default=True)),
                ("is_default", models.BooleanField(default=False)),
                ("legacy_type", models.IntegerField(unique=True)),
                ("doctype_label", models.CharField(blank=True, default="", max_length=30)),
                ("scorable", models.BooleanField(default=False)),
            ],
            options={
                "db_table": "platforms",
                "managed": True,
                "ordering": ["sortno", "legacy_type", "code"],
            },
        ),
        migrations.RunPython(seed_platforms, migrations.RunPython.noop),
        migrations.AddField(
            model_name="tagrule",
            name="platform",
            field=models.ForeignKey(
                blank=True,
                null=True,
                db_column="platform_code",
                on_delete=django.db.models.deletion.CASCADE,
                related_name="classify_rules",
                to="core.platform",
            ),
        ),
        migrations.RunPython(migrate_rule_platforms, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="tagrule",
            name="platform_value",
        ),
    ]
