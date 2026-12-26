"""编发主题设计器数据接口：bootstrap / preview / save。

设计器只编辑受控主题 JSON，视觉结果仍由 ``core.output.wechat`` 白名单编译器产生；
预览请求可要求输出编辑态 ``data-ws-target`` 标识，发布渲染不会携带这些标识。
"""

from __future__ import annotations

import json
from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from core import (
    doclist, htmlsan, rbac, scope, semantic_rules, syslog, wechat_themes,
)
from core.common import to_int
from core.decorators import require_perm
from core.models import Doc, Platform, Tag, WeChatStyle
from core.output import wechat
from core.publish_views import (
    _PREVIEW_CONTENT, _PREVIEW_TITLE, _preview_content, _preview_docs,
)


def _json_error(message: str, errors: list[dict] | None = None, status: int = 400):
    payload = {"ok": False, "error": message}
    if errors is not None:
        payload["errors"] = errors
    response = JsonResponse(payload, status=status)
    response["Cache-Control"] = "no-store"
    return response


def _read_json(request):
    try:
        payload = json.loads((request.body or b"{}").decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _spec_options(options) -> list[dict]:
    return [{"value": value, "label": label} for value, label in options]


def _designer_schema() -> dict:
    tokens = []
    for title, keys in wechat.TOKEN_GROUPS:
        group_items = []
        for key in keys:
            spec = wechat.TOKEN_SPECS[key]
            item = {
                "key": key,
                "label": spec["label"],
                "kind": spec["kind"],
                "options": _spec_options(spec.get("options") or ()),
                "targets": [
                    {"slot": slot, "property": prop}
                    for slot, prop in (spec.get("targets") or ())
                ],
            }
            group_items.append(item)
        tokens.append({"title": title, "tokens": group_items})
    elements = []
    for title, keys in wechat.ELEMENT_GROUPS:
        group_items = []
        for key in keys:
            spec = wechat.ELEMENT_SPECS[key]
            props = []
            for prop in wechat.ELEMENT_ALLOWED_PROPS.get(key, ()):
                prop_spec = wechat.ELEMENT_PROP_SPECS[prop]
                props.append({
                    "key": prop,
                    "label": prop_spec["label"],
                    "kind": prop_spec["kind"],
                    "options": _spec_options(prop_spec.get("options") or ()),
                })
            group_items.append({
                "key": key,
                "label": spec["label"],
                "slots": list(spec.get("slots") or ()),
                "props": props,
            })
        elements.append({"title": title, "elements": group_items})
    components = []
    for key in wechat.COMPONENT_ORDER:
        spec = wechat.COMPONENT_SPECS[key]
        item = {"key": key, "label": spec["label"], "kind": spec["kind"]}
        if spec["kind"] == "table":
            item["variants"] = _spec_options(spec["variants"])
            item["wrap"] = True
        else:
            item["options"] = _spec_options(spec["options"])
        components.append(item)
    return {
        "tokens": tokens,
        "elements": elements,
        "components": components,
        "markers": {
            "variants": _spec_options(wechat.MARKER_VARIANTS),
            "font_sizes": _spec_options(wechat.TOKEN_SPECS["body_size"]["options"]),
            "keywords": list(semantic_rules.label_keywords()),
        },
        "components_defaults": wechat.default_components(),
        "decorations": {
            slot: {
                "label": spec["label"],
                "assets": _spec_options(spec["assets"]),
                "label_max": spec["label_max"],
                "default_label": spec.get("default_label", ""),
            }
            for slot, spec in wechat.DECORATION_SPECS.items()
        },
        "decorations_order": list(wechat.DECORATION_ORDER),
        "block_decorations": {
            slot: {
                "label": wechat.BLOCK_DECORATION_SPECS[slot]["label"],
                "assets": _spec_options(wechat.BLOCK_DECORATION_ASSETS),
                "label_max": wechat.BLOCK_LABEL_MAX,
                "default_label": wechat.BLOCK_DECORATION_SPECS[slot]["default_label"],
            }
            for slot in wechat.BLOCK_DECORATION_ORDER
        },
        "block_decorations_order": list(wechat.BLOCK_DECORATION_ORDER),
        "marker_decorations": {
            "label": "标记装饰",
            "assets": _spec_options(wechat.BLOCK_DECORATION_ASSETS),
            "label_max": wechat.BLOCK_LABEL_MAX,
            "default_label": "标记",
        },
    }


def _serialize_theme(style: WeChatStyle) -> dict:
    base = style.slug if style.slug else wechat.get_preset(style.base)
    return {
        "id": style.id,
        "name": style.name,
        "base": base,
        "slug": style.slug or "",
        "is_preset": bool(style.slug),
        "enabled": style.enabled,
        "sortno": style.sortno,
        "description": style.description or "",
        "basis": style.basis or "",
        "summary": style.summary or "",
        "platforms": list(style.platforms.values_list("code", flat=True)),
        "tags": list(style.tags.values_list("id", flat=True)),
        "tokens": style.tokens or {},
        "elements": style.elements or {},
        "markers": style.markers or {},
        "components": (
            wechat.validate_components(style.components)
            if style.components else wechat.default_components()
        ),
        "decorations": wechat_themes.style_def(style).get("decorations")
        or wechat.default_decorations(),
        "styles": style.styles or {},
    }


def _blank_theme(base: str | None = None) -> dict:
    slug = base if base in wechat.PRESETS else wechat.DEFAULT_PRESET
    return {
        "id": 0,
        "name": "%s（自定义）" % wechat_themes.preset_config(slug)["label"],
        "base": slug,
        "slug": "",
        "is_preset": False,
        "enabled": True,
        "sortno": 0,
        "description": "",
        "basis": "",
        "summary": "",
        "platforms": [],
        "tags": [],
        "tokens": {},
        "elements": {},
        "markers": {},
        "components": wechat.default_components(),
        "decorations": wechat_themes.preset_config(slug).get("decorations")
        or wechat.default_decorations(),
        "styles": {},
    }


def _effective_meta(theme: dict) -> dict:
    base = wechat.get_preset(theme.get("base"))
    preset = wechat_themes.preset_config(base)
    tokens = theme.get("tokens") or {}
    elements = theme.get("elements") or {}
    markers = theme.get("markers") or {}
    components = theme.get("components") or {}
    decorations = theme.get("decorations") or wechat.default_decorations()
    base_styles = wechat_themes.preset_styles(base)
    return {
        "preset": {
            "slug": base,
            "label": preset["label"],
            "description": preset.get("description", ""),
            "basis": preset.get("basis", ""),
            "summary": preset.get("summary", ""),
        },
        "base_styles": preset["base_styles"],
        "base_tokens": preset["tokens"],
        "base_elements": preset["elements"],
        "base_markers": preset["markers"],
        "base_components": preset["components"],
        "base_decorations": preset.get("decorations") or wechat.default_decorations(),
        "token_bases": wechat.token_base_values(base, base_styles=base_styles),
        "resolved": {
            "tokens": {**preset["tokens"], **tokens},
            "elements": elements,
            "markers": {**preset["markers"], **markers},
            "components": components or preset["components"],
            "decorations": decorations,
        },
    }


@login_required
@require_GET
def designer_bootstrap(request):
    """返回设计器初始化数据：主题配置、预置元数据、控件 schema、示例与可选稿件。"""
    require_perm(request, "templates.manage", raise_exception=True)
    raw_id = (request.GET.get("style_id") or "").strip()
    style_id = to_int(raw_id, 0)
    copy_id = to_int(request.GET.get("copy"), 0)
    if raw_id and style_id:
        style = WeChatStyle.objects.filter(pk=style_id).first()
        if style is None:
            return _json_error("主题不存在。", status=404)
        theme = _serialize_theme(style)
    elif copy_id:
        source = WeChatStyle.objects.filter(pk=copy_id).first()
        if source is None:
            return _json_error("主题不存在。", status=404)
        theme = _serialize_theme(source)
        source_slug = source.slug if source.slug in wechat.PRESETS else wechat.get_preset(source.base)
        theme.update({
            "id": 0, "slug": "", "is_preset": False, "base": source_slug,
            "name": (theme["name"][:56] + " 副本")[:60],
            "enabled": False, "sortno": 0, "styles": {},
        })
    else:
        theme = _blank_theme((request.GET.get("base") or "").strip())
    presets = [
        {
            "slug": item["slug"],
            "label": item["label"],
            "description": item.get("description", ""),
            "basis": item.get("basis", ""),
            "summary": item.get("summary", ""),
            "components": item.get("components") or wechat.default_components(),
            "styles": item.get("base_styles") or {},
        }
        for item in wechat_themes.preset_options()
    ]
    response = JsonResponse({
        "ok": True,
        "theme": theme,
        "meta": _effective_meta(theme),
        "presets": presets,
        "schema": _designer_schema(),
        "sample": {
            "title": _PREVIEW_TITLE,
            "content": _PREVIEW_CONTENT,
        },
        "preview_docs": _preview_docs(request.user),
        "platforms": list(
            Platform.objects.order_by("sortno", "code").values("code", "name")
        ),
        "tags": list(
            Tag.objects.filter(kind__in=(2, 3, 4)).order_by("kind", "id").values("id", "name")
        ),
        "saved_at": theme.get("id") and (
            WeChatStyle.objects.filter(pk=theme["id"]).values_list("updated_at", flat=True).first()
        ),
    })
    response["Cache-Control"] = "no-store"
    return response


def _validate_theme_payload(
    payload: dict, existing: WeChatStyle | None = None
) -> tuple[dict, list[dict]]:
    errors: list[dict] = []

    def add(field: str, message: str) -> None:
        errors.append({"field": field, "message": message})

    name = str(payload.get("name") or "").strip()
    base = str(payload.get("base") or "").strip()
    if not name:
        add("name", "主题名称不能为空。")
    elif len(name) > 60:
        add("name", "主题名称不能超过 60 字。")
    if existing is not None and existing.slug:
        base = existing.slug
    if base not in wechat.PRESETS:
        add("base", "基础预设不存在。")
    try:
        sortno = int(payload.get("sortno", 0) or 0)
    except (TypeError, ValueError):
        add("sortno", "排序号需为整数。")
        sortno = 0
    if not 0 <= sortno <= 9999:
        add("sortno", "排序号需在 0–9999 之间。")

    def text_field(field: str, fallback: str = "") -> str:
        if field not in payload and existing is not None:
            return str(getattr(existing, field) or fallback)
        return str(payload.get(field) or "").strip()

    description = text_field("description")
    basis = text_field("basis")
    summary = text_field("summary")
    for label, value in (("说明", description), ("依据", basis), ("摘要", summary)):
        if len(value) > 200:
            add("description" if label == "说明" else ("basis" if label == "依据" else "summary"),
                "%s不能超过 200 字。" % label)

    tokens: dict = {}
    try:
        tokens = wechat.validate_tokens(payload.get("tokens") or {})
    except ValueError as exc:
        add("tokens", str(exc))
    elements: dict = {}
    try:
        elements = wechat.validate_elements(payload.get("elements") or {})
    except ValueError as exc:
        add("elements", str(exc))
    markers: dict = {}
    try:
        markers = wechat.validate_markers(payload.get("markers") or {})
    except ValueError as exc:
        add("markers", str(exc))
    components: dict = wechat.default_components()
    try:
        components = wechat.validate_components(
            payload.get("components") if payload.get("components") is not None
            else wechat.default_components()
        )
    except ValueError as exc:
        add("components", str(exc))
    decorations: dict = wechat.default_decorations()
    try:
        if "decorations" in payload:
            decorations = wechat.validate_decorations(payload.get("decorations") or {})
        elif existing is not None:
            decorations = wechat.validate_decorations(existing.decorations or {})
    except ValueError as exc:
        add("decorations", str(exc))
    if decorations.get("markers"):
        decorations["markers"] = {
            keyword: item for keyword, item in decorations["markers"].items()
            if keyword in markers
        }

    platform_codes = [str(code) for code in (payload.get("platforms") or [])]
    platforms = list(Platform.objects.filter(code__in=platform_codes))
    tag_ids: list[int] = []
    for raw_tag in payload.get("tags") or []:
        try:
            tag_ids.append(int(raw_tag))
        except (TypeError, ValueError):
            add("tags", "标签参数不正确。")
            break
    tags = list(Tag.objects.filter(pk__in=tag_ids, kind__in=(2, 3, 4)))

    enabled = payload.get("enabled", True if existing is None else existing.enabled)
    theme = {
        "name": name,
        "base": base if base in wechat.PRESETS else wechat.DEFAULT_PRESET,
        "sortno": sortno,
        "enabled": bool(enabled),
        "description": description,
        "basis": basis,
        "summary": summary,
        "tokens": tokens,
        "elements": elements,
        "markers": markers,
        "components": components,
        "decorations": decorations,
        "platforms": platforms,
        "tags": tags,
    }
    return theme, errors


@login_required
@require_POST
def designer_preview(request):
    """按设计器草稿 JSON 渲染编辑态预览，不写库。"""
    require_perm(request, "templates.manage", raise_exception=True)
    payload = _read_json(request)
    if payload is None:
        return _json_error("请求数据格式不正确。")
    base = str(payload.get("base") or "").strip()
    if base not in wechat.PRESETS:
        base = wechat.DEFAULT_PRESET
    try:
        tokens = wechat.validate_tokens(payload.get("tokens") or {})
        elements = wechat.validate_elements(payload.get("elements") or {})
        markers = wechat.validate_markers(payload.get("markers") or {})
        components = wechat.validate_components(
            payload.get("components") if payload.get("components") is not None
            else wechat.default_components()
        )
        decorations = wechat.validate_decorations(payload.get("decorations") or {})
    except ValueError as exc:
        return _json_error(str(exc))

    doc_id = to_int(payload.get("doc_id"), 0)
    if doc_id:
        if not rbac.has_perm(request.user, "docs.export"):
            return _json_error("无权预览该稿件。", status=403)
        doc = (
            Doc.objects.filter(pk=doc_id)
            .filter(doclist.pool_q())
            .filter(scope.filter_q(request.user))
            .only("id", "title", "content")
            .first()
        )
        if doc is None or not scope.can_read(request.user, doc):
            return _json_error("稿件不存在或无权访问。", status=404)
        title = doc.title or ""
        content = htmlsan.clean(doc.content or "")
    else:
        title = str(payload.get("title") or "").strip() or _PREVIEW_TITLE
        if isinstance(payload.get("content"), str):
            content = htmlsan.clean(payload["content"])
        else:
            content = _preview_content(markers)

    base_styles = wechat_themes.preset_styles(base)
    result = wechat.render_preview(
        title, content, base, tokens=tokens, elements=elements,
        markers=markers, base_styles=base_styles, components=components,
        decorations=decorations,
        strip_markers=payload.get("strip_markers", True) is not False,
        editor_targets=payload.get("editor_targets", True) is not False,
    )
    slots = wechat.compile_theme(
        base, tokens, elements, base_styles=base_styles, components=components,
    )
    response = JsonResponse({
        "ok": True,
        "html": result["html"],
        "title_html": result["title_html"],
        "body_html": result["body_html"],
        "slots": slots,
        "token_bases": wechat.token_base_values(base, base_styles=base_styles),
        "element_base": wechat.element_defaults(
            base, tokens, base_styles=base_styles, components=components
        ),
        "marker_base": wechat.marker_defaults(
            base, tokens, elements, base_styles=base_styles, components=components
        ),
        "components": components,
        "decorations": decorations,
        "style_catalog": result["style_catalog"],
        "stats": {
            "image_count": result["image_count"],
            "table_count": result["table_count"],
            "link_count": result["link_count"],
            "marker_count": result["marker_count"],
            "block_count": len(result["blocks"]),
        },
        "editor_targets": result.get("editor_targets", True),
    })
    response["Cache-Control"] = "no-store"
    return response


@login_required
@require_POST
def designer_save(request):
    """保存设计器主题草稿；校验与表单保存共用同一套白名单规则。"""
    require_perm(request, "templates.manage", raise_exception=True)
    payload = _read_json(request)
    if payload is None:
        return _json_error("请求数据格式不正确。")
    style_id = to_int(payload.get("style_id") or payload.get("id"), 0)
    existing = WeChatStyle.objects.filter(pk=style_id).first() if style_id else None
    if style_id and existing is None:
        return _json_error("主题不存在。", status=404)
    theme, errors = _validate_theme_payload(payload, existing)
    if not errors and WeChatStyle.objects.filter(
        name=theme["name"]
    ).exclude(pk=existing.pk if existing else 0).exists():
        errors.append({"field": "name", "message": "主题名称已存在。"})
    if errors:
        return _json_error(errors[0]["message"], errors)

    now = datetime.now()
    try:
        with transaction.atomic():
            if existing is None:
                style = WeChatStyle.objects.create(
                    name=theme["name"], base=theme["base"], tokens=theme["tokens"],
                    elements=theme["elements"], markers=theme["markers"],
                    components=theme["components"], decorations=theme["decorations"],
                    description=theme["description"],
                    basis=theme["basis"], summary=theme["summary"],
                    enabled=theme["enabled"], sortno=theme["sortno"],
                    created_at=now, updated_at=now,
                )
                action_name = "新增"
            else:
                style = existing
                style.name = theme["name"]
                style.base = theme["base"]
                style.tokens = theme["tokens"]
                style.elements = theme["elements"]
                style.markers = theme["markers"]
                style.components = theme["components"]
                style.decorations = theme["decorations"]
                style.description = theme["description"]
                style.basis = theme["basis"]
                style.summary = theme["summary"]
                style.enabled = theme["enabled"]
                style.sortno = theme["sortno"]
                style.updated_at = now
                style.save()
                action_name = "修改"
            style.platforms.set(theme["platforms"])
            style.tags.set(theme["tags"])
    except IntegrityError:
        return _json_error("主题保存失败，请检查名称是否重复。")

    syslog.log_event(
        actor=request.user, category="resource", action="wechat_style_save",
        summary="%s编发主题：%s" % (action_name, style.name),
        target_type="wechat_style", target_id=style.id, target_label=style.name,
    )
    serialized = _serialize_theme(style)
    response = JsonResponse({
        "ok": True,
        "theme": serialized,
        "meta": _effective_meta(serialized),
    })
    response["Cache-Control"] = "no-store"
    return response


@login_required
@require_POST
def designer_reset_preset(request):
    """恢复预置方案的数据库初始规则（仅预置行可用）。"""
    require_perm(request, "templates.manage", raise_exception=True)
    payload = _read_json(request)
    if payload is None:
        return _json_error("请求数据格式不正确。")
    style_id = to_int(payload.get("style_id") or payload.get("id"), 0)
    style = WeChatStyle.objects.filter(pk=style_id).first() if style_id else None
    if style is None:
        return _json_error("主题不存在。", status=404)
    if not style.slug or style.slug not in wechat.PRESETS:
        return _json_error("只有预置方案可以恢复默认。")
    seed = wechat.PRESETS[style.slug]
    now = datetime.now()
    style.tokens = {}
    style.elements = {}
    style.markers = {}
    style.components = wechat.default_components()
    style.decorations = {}
    style.styles = {key: seed.get(key, "") for key in wechat.STYLE_KEYS}
    style.description = seed.get("description", "")
    style.basis = seed.get("basis", "")
    style.summary = seed.get("summary", "")
    style.base = style.slug
    style.enabled = True
    style.updated_at = now
    label = seed.get("label", style.slug)
    if not WeChatStyle.objects.filter(name=label).exclude(pk=style.pk).exists():
        style.name = label
    style.save()
    syslog.log_event(
        actor=request.user, category="resource", action="wechat_style_reset",
        summary="恢复预置主题默认：%s" % style.name,
        target_type="wechat_style", target_id=style.id, target_label=style.name,
    )
    serialized = _serialize_theme(style)
    response = JsonResponse({
        "ok": True,
        "theme": serialized,
        "meta": _effective_meta(serialized),
    })
    response["Cache-Control"] = "no-store"
    return response


@login_required
@require_GET
def designer_page(request):
    """新版可视化主题设计器页面（中心画布 + 选中上下文检查器）。"""
    require_perm(request, "templates.manage", raise_exception=True)
    style_id = to_int(request.GET.get("style_id"), 0)
    copy_id = to_int(request.GET.get("copy"), 0)
    base = (request.GET.get("base") or "").strip()
    if base not in wechat.PRESETS:
        base = wechat.DEFAULT_PRESET
    if style_id and not WeChatStyle.objects.filter(pk=style_id).exists():
        return render(request, "publish/designer.html", {
            "missing": True, "style_id": 0, "copy_id": 0, "base": base,
        }, status=404)
    return render(request, "publish/designer.html", {
        "missing": False,
        "style_id": style_id,
        "copy_id": copy_id,
        "base": base,
        "designer_config": {
            "style_id": style_id,
            "copy_id": copy_id,
            "base": base,
            "bootstrap_url": reverse("publish_designer_bootstrap"),
            "preview_url": reverse("publish_designer_preview"),
            "save_url": reverse("publish_designer_save"),
            "reset_url": reverse("publish_designer_reset_preset"),
            "list_url": reverse("publish_styles"),
        },
    })
