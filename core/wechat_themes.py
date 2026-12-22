"""编发主题解析：后台管理页与扩展 API 共用（模型暂保留 WeChatStyle 名称）。

预置方案（slug = standard / magazine / brief）持久化在 wechat_style 中并可编辑；
自定义主题继承所基于预置方案当前的样式、全局参数、元素覆盖、标记块与组件配置，
再叠加自身覆盖；无数据库或预置行缺失时回退 ``core.output.wechat.PRESETS`` 种子。
"""

from __future__ import annotations

from core.models import DocTag, WeChatStyle
from core.output import wechat

PRESET_SLUGS = tuple(wechat.PRESETS)


def _clean(func, raw, default):
    try:
        return func(raw or {})
    except ValueError:
        return default


def _merge_elements(base: dict, own: dict) -> dict:
    merged: dict[str, dict] = {}
    for key, value in (base or {}).items():
        if isinstance(value, dict):
            merged[key] = dict(value)
    for key, value in (own or {}).items():
        if isinstance(value, dict):
            merged.setdefault(key, {}).update(value)
    return merged


def _preset_row(slug: str) -> WeChatStyle | None:
    if slug not in wechat.PRESETS:
        return None
    try:
        return WeChatStyle.objects.filter(slug=slug).first()
    except Exception:  # noqa: BLE001 —— 无数据库单元测试回退种子
        return None


def _preset_def(slug: str, row: WeChatStyle | None = None) -> dict:
    slug = wechat.get_preset(slug)
    seed = wechat.PRESETS[slug]
    if row is None:
        row = _preset_row(slug)
    if row is not None:
        try:
            base_styles = wechat.base_styles_for(slug, row.styles or {})
        except ValueError:
            base_styles = wechat.base_styles_for(slug)
        components = _clean(
            wechat.validate_components,
            row.components if row.components else None,
            wechat.default_components(),
        )
        decorations = _clean(
            wechat.validate_decorations,
            row.decorations if row.decorations else None,
            wechat.default_decorations(),
        )
        tokens = _clean(wechat.validate_tokens, row.tokens, {})
        elements = _clean(wechat.validate_elements, row.elements, {})
        markers = _clean(wechat.validate_markers, row.markers, {})
        label = row.name or seed.get("label", slug)
        description = row.description or seed.get("description", "")
        basis = row.basis or seed.get("basis", "")
        summary = row.summary or seed.get("summary", "")
        style_id = row.id
        enabled = row.enabled
        sortno = row.sortno
    else:
        base_styles = wechat.base_styles_for(slug)
        components = wechat.default_components()
        decorations = wechat.default_decorations()
        tokens, elements, markers = {}, {}, {}
        label = seed.get("label", slug)
        description = seed.get("description", "")
        basis = seed.get("basis", "")
        summary = seed.get("summary", "")
        style_id = 0
        enabled = True
        sortno = 0
    return {
        "key": slug,
        "label": label,
        "base": slug,
        "slug": slug,
        "builtin": True,
        "is_preset": True,
        "style_id": style_id,
        "enabled": enabled,
        "sortno": sortno,
        "description": description,
        "basis": basis,
        "summary": summary,
        "accent": wechat.theme_accent(
            slug, tokens, elements, base_styles=base_styles, components=components
        ),
        "tokens": tokens,
        "elements": elements,
        "markers": markers,
        "components": components,
        "decorations": decorations,
        "base_styles": base_styles,
    }


def preset_config(slug: str) -> dict:
    """预置方案的当前配置（数据库行优先，缺失回退种子）。"""
    return _preset_def(slug)


def preset_options() -> list[dict]:
    return [_preset_def(slug) for slug in PRESET_SLUGS]


def preset_styles(slug: str) -> dict[str, str]:
    return _preset_def(slug)["base_styles"]


def style_def(style: WeChatStyle) -> dict:
    if style.slug:
        return _preset_def(style.slug, style)
    base = wechat.get_preset(style.base)
    preset = _preset_def(base)
    own_tokens = _clean(wechat.validate_tokens, style.tokens, {})
    tokens = {**preset["tokens"], **own_tokens}
    own_elements = _clean(wechat.validate_elements, style.elements, {})
    elements = _merge_elements(preset["elements"], own_elements)
    own_markers = _clean(wechat.validate_markers, style.markers, {})
    markers = {**preset["markers"], **own_markers}
    raw_components = getattr(style, "components", None) or {}
    if raw_components:
        try:
            components = wechat.resolve_components(raw_components, preset["components"])
        except ValueError:
            components = preset["components"]
    else:
        components = preset["components"]
    raw_decorations = getattr(style, "decorations", None) or {}
    if raw_decorations:
        try:
            decorations = wechat.validate_decorations(raw_decorations)
        except ValueError:
            decorations = preset["decorations"]
    else:
        decorations = preset["decorations"]
    base_styles = preset["base_styles"]
    description = style.description or ""
    summary = style.summary or (
        "基于%s · %s" % (preset["label"], preset["summary"])
        if preset["summary"] else "基于%s" % preset["label"]
    )
    basis = style.basis or preset["basis"]
    return {
        "key": "custom:%d" % style.id,
        "label": style.name,
        "base": base,
        "slug": "",
        "builtin": False,
        "is_preset": False,
        "style_id": style.id,
        "enabled": style.enabled,
        "sortno": style.sortno,
        "description": description,
        "basis": basis,
        "summary": summary,
        "accent": wechat.theme_accent(
            base, tokens, elements, base_styles=base_styles, components=components
        ),
        "tokens": tokens,
        "elements": elements,
        "markers": markers,
        "components": components,
        "decorations": decorations,
        "base_styles": base_styles,
    }


def for_key(key: str) -> dict | None:
    key = (key or "").strip()
    if key in wechat.PRESETS:
        return _preset_def(key)
    if key.startswith("custom:"):
        raw_id = key[7:]
        try:
            style_id = int(raw_id) if raw_id.isascii() and raw_id.isdigit() else 0
        except ValueError:
            style_id = 0
        if style_id <= 0:
            return None
        try:
            style = WeChatStyle.objects.filter(pk=style_id, enabled=True).first()
        except Exception:  # noqa: BLE001
            return None
        if style is None:
            return None
        if style.slug:
            return _preset_def(style.slug, style)
        return style_def(style)
    return None


def auto_style(doc) -> dict | None:
    """按排序取首个命中当前稿件的启用自定义主题（预置方案不参与自动匹配）。"""
    if doc is None:
        return None
    doc_tag_ids: set[int] | None = None
    try:
        styles = (
            WeChatStyle.objects.filter(enabled=True)
            .prefetch_related("platforms", "tags")
            .order_by("sortno", "id")
        )
    except Exception:  # noqa: BLE001
        return None
    for style in styles:
        if style.slug:
            continue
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
    items: list[dict] = []
    seen_presets: set[str] = set()
    try:
        rows = list(WeChatStyle.objects.order_by("sortno", "id"))
    except Exception:  # noqa: BLE001
        rows = []
    for style in rows:
        if style.slug:
            if style.slug not in wechat.PRESETS:
                continue
            seen_presets.add(style.slug)
            if not style.enabled:
                continue
            data = _preset_def(style.slug, style)
        else:
            if not style.enabled:
                continue
            data = style_def(style)
        items.append({
            "slug": data["key"],
            "key": data["key"],
            "label": data["label"],
            "builtin": bool(data["builtin"]),
            "description": data.get("description", ""),
            "basis": data.get("basis", ""),
            "summary": data.get("summary", ""),
            "accent": data.get("accent", ""),
        })
    for slug in PRESET_SLUGS:
        if slug in seen_presets:
            continue
        data = _preset_def(slug, None)
        items.append({
            "slug": data["key"],
            "key": data["key"],
            "label": data["label"],
            "builtin": True,
            "description": data.get("description", ""),
            "basis": data.get("basis", ""),
            "summary": data.get("summary", ""),
            "accent": data.get("accent", ""),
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
