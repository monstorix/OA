"""节目单日常格式规则：条目标题前缀与复制节目单文本模板。

这些规则服务于节目单日常编排与复制，不再挂在输出方案（原表单类型）上：
切换打印/导出方案不应改变条目标题前缀或复制出的节目单文本。
"""

from __future__ import annotations

from django.db import transaction

from core.formtypes import DEFAULT_TEXT_HEAD, DEFAULT_TEXT_ITEM, DEFAULT_TITLE_PREFIX
from core.models import FormType, SiteSetting

KEYS = {
    "title_prefix": "rundown_title_prefix",
    "text_head": "rundown_text_head",
    "text_item": "rundown_text_item",
}
LIMITS = {
    "title_prefix": 60,
    "text_head": 200,
    "text_item": 120,
}
DEFAULTS = {
    "title_prefix": DEFAULT_TITLE_PREFIX,
    "text_head": DEFAULT_TEXT_HEAD,
    "text_item": DEFAULT_TEXT_ITEM,
}


def _legacy_value(field: str) -> str:
    """站点设置尚未写入时，回退旧 FormType(rundown) 上保存的同名字段。"""
    row = FormType.objects.filter(code="rundown").first()
    if row is None:
        return ""
    return (getattr(row, field, "") or "").strip()


def _get(field: str) -> str:
    default = DEFAULTS[field]
    row = (
        SiteSetting.objects.filter(setting_key=KEYS[field])
        .values_list("setting_value", flat=True)
        .first()
    )
    if row is not None:
        return (row or "").strip() or default
    return _legacy_value(field) or default


def get_rules() -> dict[str, str]:
    return {field: _get(field) for field in KEYS}


def title_prefix() -> str:
    return _get("title_prefix")


def text_patterns() -> tuple[str, str]:
    return _get("text_head"), _get("text_item")


def clean_rules(data: dict) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for field, limit in LIMITS.items():
        value = (data.get(field) or "").strip()[:limit]
        cleaned[field] = value or DEFAULTS[field]
    return cleaned


@transaction.atomic
def save_rules(data: dict) -> dict[str, str]:
    cleaned = clean_rules(data)
    for field, value in cleaned.items():
        SiteSetting.objects.update_or_create(
            setting_key=KEYS[field],
            defaults={"setting_value": value},
        )
    return cleaned
