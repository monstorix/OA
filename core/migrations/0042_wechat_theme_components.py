"""主题组件化与预置方案数据化。

- WeChatStyle 增加 slug/描述/依据/摘要、组件配置与基础槽位样式字段；
- 将内置 standard / magazine / brief 三套排版规则写入 wechat_style，成为可编辑、
  可复制、可启停但不可删除的预置方案；无数据库配置时渲染器仍回退代码种子。
"""

from datetime import datetime

from django.db import migrations, models


def seed_presets(apps, schema_editor):
    from core.output import wechat

    WeChatStyle = apps.get_model("core", "WeChatStyle")
    now = datetime.now()
    for index, (slug, seed) in enumerate(wechat.PRESETS.items()):
        if WeChatStyle.objects.filter(slug=slug).exists():
            continue
        name = seed.get("label", slug)
        if WeChatStyle.objects.filter(name=name).exists():
            name = "%s（预置）" % name
        WeChatStyle.objects.create(
            name=name,
            slug=slug,
            base=slug,
            description=seed.get("description", ""),
            basis=seed.get("basis", ""),
            summary=seed.get("summary", ""),
            tokens={},
            elements={},
            markers={},
            components=wechat.default_components(),
            styles={key: seed.get(key, "") for key in wechat.STYLE_KEYS},
            enabled=True,
            sortno=index,
            created_at=now,
            updated_at=now,
        )


def unseed_presets(apps, schema_editor):
    from core.output import wechat

    WeChatStyle = apps.get_model("core", "WeChatStyle")
    WeChatStyle.objects.filter(slug__in=list(wechat.PRESETS)).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0041_reporter_read_scope"),
    ]

    operations = [
        migrations.AddField(
            model_name="wechatstyle",
            name="slug",
            field=models.CharField(blank=True, max_length=20, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="wechatstyle",
            name="description",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="wechatstyle",
            name="basis",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="wechatstyle",
            name="summary",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="wechatstyle",
            name="components",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="wechatstyle",
            name="styles",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.RunPython(seed_presets, unseed_presets),
    ]
