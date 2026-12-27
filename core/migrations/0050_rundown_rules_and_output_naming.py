"""节目单日常规则独立存储，并统一输出方案默认名称。

把旧 FormType(rundown) 上的标题前缀与复制文本模板复制到 site_settings；
之后输出方案切换不再影响节目单的日常格式规则。同时把内置默认方案名
「串联单」统一为「节目单」，与日常功能命名保持一致。
"""

from django.db import migrations


RULE_KEYS = (
    ("title_prefix", "rundown_title_prefix"),
    ("text_head", "rundown_text_head"),
    ("text_item", "rundown_text_item"),
)


def forward(apps, schema_editor):
    FormType = apps.get_model("core", "FormType")
    SiteSetting = apps.get_model("core", "SiteSetting")
    legacy = FormType.objects.filter(code="rundown").first()
    if legacy is not None:
        for field, key in RULE_KEYS:
            value = (getattr(legacy, field, "") or "").strip()
            if value and not SiteSetting.objects.filter(setting_key=key).exists():
                SiteSetting.objects.create(setting_key=key, setting_value=value)
        if (legacy.name or "").strip() == "串联单":
            legacy.name = "节目单"
            legacy.remark = "节目单打印与导出；绑定节目单数据"
            legacy.save(update_fields=["name", "remark"])


def backward(apps, schema_editor):
    SiteSetting = apps.get_model("core", "SiteSetting")
    FormType = apps.get_model("core", "FormType")
    SiteSetting.objects.filter(
        setting_key__in=[key for _field, key in RULE_KEYS]
    ).delete()
    legacy = FormType.objects.filter(code="rundown", name="节目单").first()
    if legacy is not None:
        legacy.name = "串联单"
        legacy.remark = "播出串联单；绑定串联单数据"
        legacy.save(update_fields=["name", "remark"])


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0049_rundown_single_column"),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
