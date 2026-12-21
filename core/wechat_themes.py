"""编发主题解析：后台管理页与扩展 API 共用（模型暂保留 WeChatStyle 名称）。"""

from __future__ import annotations

from core.models import DocTag, WeChatStyle
from core.output import wechat


def style_def(style: WeChatStyle) -> dict:
    try:
        tokens = wechat.validate_tokens(style.tokens or {})
    except ValueError:
        tokens = {}
    try:
        elements = wechat.validate_elements(getattr(style, "elements", None) or {})
    except ValueError:
        elements = {}
    try:
        markers = wechat.validate_markers(getattr(style, "markers", None) or {})
    except ValueError:
        markers = {}
    return {
        "key": "custom:%d" % style.id,
        "label": style.name,
        "base": wechat.get_preset(style.base),
        "tokens": tokens,
        "elements": elements,
        "markers": markers,
    }


def for_key(key: str) -> dict | None:
    key = (key or "").strip()
    if key in wechat.PRESETS:
        return {
            "key": key,
            "label": wechat.PRESETS[key]["label"],
            "base": key,
            "tokens": {},
            "elements": {},
            "markers": {},
        }
    if key.startswith("custom:"):
        raw_id = key[7:]
        try:
            style_id = int(raw_id) if raw_id.isascii() and raw_id.isdigit() else 0
        except ValueError:
            style_id = 0
        if style_id <= 0:
            return None
        style = WeChatStyle.objects.filter(pk=style_id, enabled=True).first()
        return style_def(style) if style is not None else None
    return None


def auto_style(doc) -> dict | None:
    """按排序取首个命中当前稿件的启用主题。"""
    if doc is None:
        return None
    doc_tag_ids: set[int] | None = None
    styles = (
        WeChatStyle.objects.filter(enabled=True)
        .prefetch_related("platforms", "tags")
        .order_by("sortno", "id")
    )
    for style in styles:
        platform_codes = [p.code for p in style.platforms.all()]
        if platform_codes and doc.platform_id not in platform_codes:
            continue
        need_tags = [t.id for t in style.tags.all()]
        if need_tags:
            if doc_tag_ids is None:
                doc_tag_ids = set(
                    DocTag.objects.filter(doc_id=doc.id).values_list("tag_id", flat=True)
                )
            if not doc_tag_ids.intersection(need_tags):
                continue
        return style_def(style)
    return None


def options() -> list[dict]:
    items = [
        {"slug": slug, "label": data["label"], "builtin": True}
        for slug, data in wechat.PRESETS.items()
    ]
    for style in WeChatStyle.objects.filter(enabled=True).order_by("sortno", "id"):
        items.append({
            "slug": "custom:%d" % style.id,
            "label": style.name,
            "builtin": False,
        })
    return items


def resolve(theme_key: str, doc) -> tuple[dict, bool]:
    """返回 (主题, 是否手动指定)；无效主题回退自动匹配/默认预设。"""
    manual = (theme_key or "").strip()
    if manual:
        style = for_key(manual)
        if style is not None:
            return style, True
    if doc is not None:
        style = auto_style(doc)
        if style is not None:
            return style, False
    return for_key(wechat.DEFAULT_PRESET), False
