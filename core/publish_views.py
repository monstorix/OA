"""内容编发：主题管理、扩展安装指引与扩展包下载。

OA 提供稿件检索与渲染接口、主题维护（全局参数与标记关键词分块样式）和扩展分发；
实际选稿、排版与插入由浏览器扩展在受支持的编辑器中完成（当前适配公众号编辑器）。
"""

from __future__ import annotations

import html
import json
import logging
import re
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core import (
    doclist, extension_signing, htmlsan, rbac, scope, semantic_rules, syslog, wechat_themes,
)
from core.common import to_int
from core.decorators import require_perm
from core.models import Doc, Platform, Tag, WeChatStyle
from core.output import wechat

logger = logging.getLogger("oa.publish")

STYLE_MESSAGES = {
    "saved": "主题已保存。",
    "deleted": "主题已删除。",
    "toggled": "主题启用状态已更新。",
    "reset": "预置方案已恢复默认。",
    "preset_locked": "预置方案不可删除，可停用或恢复默认。",
}
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

# 扩展源目录与需要打进安装包的公共文件（manifest 由代码按浏览器选择并补齐 host_permissions）。
_EXTENSION_DIR = Path(settings.BASE_DIR) / "extensions" / "content-bridge"
_EXTENSION_FILES = (
    "panel.html", "panel.css", "panel.js",
    "adapters/wechat/content.js", "adapters/wechat/page-bridge.js",
    "background.js",
    "icon-16.png", "icon-32.png", "icon-48.png", "icon-96.png", "icon-128.png",
)



def _publish_access(user) -> bool:
    return rbac.has_perm(user, "docs.export") or rbac.has_perm(user, "templates.manage")


def _post_tokens(request) -> dict:
    raw = {}
    for key in wechat.TOKEN_ORDER:
        value = (request.POST.get("token_" + key) or "").strip()
        if value:
            raw[key] = value
    return raw


def _post_elements(request) -> dict:
    raw: dict[str, dict] = {}
    for element in wechat.ELEMENT_ORDER:
        for prop in wechat.ELEMENT_PROP_ORDER:
            value = (
                request.POST.get("element_%s_%s" % (element, prop)) or ""
            ).strip()
            if value:
                raw.setdefault(element, {})[prop] = value
    return raw


def _post_components(request) -> dict:
    raw: dict = {}
    for key in wechat.COMPONENT_ORDER:
        spec = wechat.COMPONENT_SPECS[key]
        if spec["kind"] == "table":
            raw["table"] = {
                "variant": (request.POST.get("component_table_variant") or "bordered").strip(),
                "wrap": request.POST.get("component_table_wrap") in ("1", "on", "true"),
            }
        else:
            raw[key] = (
                request.POST.get("component_" + key) or wechat.COMPONENT_DEFAULTS[key]
            ).strip()
    return raw


def _post_markers(request) -> dict:
    keywords: list[str] = []
    prefixes = (
        "marker_variant__", "marker_background__", "marker_accent__",
        "marker_bold__", "marker_font_size__", "marker_text_color__",
    )
    for key in request.POST.keys():
        for prefix in prefixes:
            if key.startswith(prefix):
                keyword = key[len(prefix):].strip()
                if keyword and keyword not in keywords:
                    keywords.append(keyword)
                break
    raw = {}
    for keyword in keywords:
        variant = (request.POST.get("marker_variant__" + keyword) or "inherit").strip()
        background = (request.POST.get("marker_background__" + keyword) or "").strip()
        accent = (request.POST.get("marker_accent__" + keyword) or "").strip()
        bold = request.POST.get("marker_bold__" + keyword) == "1"
        font_size = (request.POST.get("marker_font_size__" + keyword) or "").strip()
        text_color = (request.POST.get("marker_text_color__" + keyword) or "").strip()
        if variant != "inherit" or bold or font_size or text_color:
            item = {
                "variant": variant, "background": background,
                "accent": accent, "bold": bold,
            }
            if font_size:
                item["font_size"] = font_size
            if text_color:
                item["text_color"] = text_color
            raw[keyword] = item
    return raw

# ------------------------------------------------------------------ 扩展分发
def _extension_origin(request) -> str:
    """当前请求对应的站点 origin（保留端口，供扩展连接配置使用）。"""
    scheme = (request.scheme or "http").lower()
    if scheme not in ("http", "https"):
        scheme = "http"
    try:
        host = request.get_host().strip().split("/")[0]
    except Exception:
        host = ""
    if not host:
        return ""
    return "%s://%s" % (scheme, host)


def _patched_manifest(path: Path, request, browser: str = "firefox") -> bytes:
    """按当前站点保留最小 host_permissions：目标编辑器页面由 content_scripts 注入（当前公众号）。

    Firefox 若在站点本机安全配置了 gecko_id（用于多实例各自签名），同步覆盖清单中的扩展 ID。
    """
    manifest = json.loads(path.read_text(encoding="utf-8"))
    origin = _extension_origin(request)
    hosts = ["https://mp.weixin.qq.com/*"]
    if origin:
        parsed = urlparse(origin)
        hostname = parsed.hostname or ""
        if hostname:
            hosts = ["%s://%s/*" % (parsed.scheme or "http", hostname)] + hosts
    manifest["host_permissions"] = hosts
    if browser == "firefox":
        gecko_id = extension_signing.gecko_id_override()
        if gecko_id:
            manifest.setdefault("browser_specific_settings", {}).setdefault(
                "gecko", {}
            )["id"] = gecko_id
    return json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")


def _extension_versions() -> dict:
    """从清单读取版本与最低浏览器要求，页面文案不再另写一份。"""
    def _read(name: str) -> dict:
        try:
            return json.loads((_EXTENSION_DIR / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    firefox = _read("manifest.json")
    chrome = _read("manifest.chrome.json")
    gecko = (firefox.get("browser_specific_settings") or {}).get("gecko") or {}
    return {
        "version": str(firefox.get("version") or chrome.get("version") or ""),
        "firefox": str(gecko.get("strict_min_version") or ""),
        "chrome": str(chrome.get("minimum_chrome_version") or ""),
    }


def _write_zip_entry(archive: ZipFile, arcname: str, data: bytes) -> None:
    """固定时间戳写入 zip 条目，保证同内容多次构建字节一致（签名缓存键稳定）。"""
    info = ZipInfo(arcname, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    archive.writestr(info, data)


def _build_extension_package(browser: str, request) -> bytes:
    manifest_name = "manifest.json" if browser == "firefox" else "manifest.chrome.json"
    manifest_path = _EXTENSION_DIR / manifest_name
    if not manifest_path.is_file():
        raise Http404
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for name in _EXTENSION_FILES:
            path = _EXTENSION_DIR / name
            if path.is_file():
                _write_zip_entry(archive, name, path.read_bytes())
        _write_zip_entry(
            archive, "manifest.json", _patched_manifest(manifest_path, request, browser)
        )
        readme = _EXTENSION_DIR / "README.md"
        if readme.is_file():
            _write_zip_entry(archive, "README.md", readme.read_bytes())
    return buffer.getvalue()


@login_required
@require_GET
def publish_guide(request):
    """内容编发入口：有编辑权限时进入主题/样式定制，?guide=1 查看安装指引。"""
    if not _publish_access(request.user):
        raise PermissionDenied
    # 有主题管理权限的用户默认进入设置/定制页；?guide=1 时才查看安装指引。
    if rbac.has_perm(request.user, "templates.manage") and request.GET.get("guide") != "1":
        return redirect("publish_styles")
    versions = _extension_versions()
    firefox_min = versions["firefox"] or "142.0"
    chrome_min = versions["chrome"] or "116"
    signing = extension_signing.status()
    return render(request, "publish/guide.html", {
        "oa_origin": _extension_origin(request) or request.get_host(),
        "can_manage_styles": rbac.has_perm(request.user, "templates.manage"),
        "can_manage_tokens": rbac.has_perm(request.user, "api.manage"),
        "extension_version": versions["version"],
        "browser_min": {"firefox": firefox_min, "chrome": chrome_min},
        "signing_ready": bool(signing["configured"]),
        "signing_error": bool(signing["error"]),
        "downloads": [
            {
                "browser": "firefox",
                "label": "Firefox 扩展（XPI）",
                "hint": (
                    "Firefox %s 及以上 · 自动签名（首次下载可能等待）" % firefox_min
                    if signing["configured"] else "Firefox %s 及以上" % firefox_min
                ),
                "url": reverse("publish_extension_download", args=["firefox"]),
            },
            {
                "browser": "chrome",
                "label": "Chrome / Edge 扩展（ZIP）",
                "hint": "Chrome / Edge %s 及以上" % chrome_min,
                "url": reverse("publish_extension_download", args=["chrome"]),
            },
        ],
    })


@require_GET
def legacy_wechat_redirect(request, rest: str = ""):
    """旧 `/wechat/` 入口 302 重定向到 `/publish/`（兼容旧书签）。"""
    target = "/publish/" + (rest or "")
    query = request.META.get("QUERY_STRING") or ""
    if query:
        target += "?" + query
    return HttpResponseRedirect(target)


def _sign_error_response(request, key: str, message: str):
    """签名失败时的可读错误页：提供重试、未签名兜底与返回指引。"""
    download_url = reverse("publish_extension_download", args=[key])
    return render(
        request,
        "publish/sign_error.html",
        {
            "sign_error": message,
            "retry_url": download_url,
            "unsigned_url": download_url + "?unsigned=1",
            "guide_url": reverse("publish_guide") + "?guide=1",
        },
        status=503,
    )


@login_required
@require_GET
def publish_extension_download(request, browser: str):
    """按浏览器打包扩展安装文件；Firefox 自动签名改为“先提交后查询”的等待流程。"""
    if not _publish_access(request.user):
        raise PermissionDenied
    key = (browser or "").strip().lower()
    if key not in ("firefox", "chrome"):
        raise Http404
    data = _build_extension_package(key, request)
    signed = False
    cached = False
    unsigned = (request.GET.get("unsigned") or "").strip() == "1"
    if key == "firefox" and not unsigned:
        config, config_error = extension_signing.resolve_config()
        if config_error:
            logger.warning("Firefox 扩展签名配置异常：%s", config_error)
            return _sign_error_response(request, key, config_error)
        if config is not None:
            try:
                result = extension_signing.prepare_firefox_download(data)
            except extension_signing.SigningError as exc:
                logger.warning("Firefox 扩展自动签名失败：%s", str(exc))
                return _sign_error_response(request, key, str(exc))
            if result["state"] == "signed":
                data = result["data"]
                signed = True
                cached = bool(result.get("cached"))
            elif result["state"] == "pending":
                wait_response = render(
                    request,
                    "publish/sign_wait.html",
                    {
                        "sign_state": "pending",
                        "sign_message": result.get("message", ""),
                        "download_url": reverse(
                            "publish_extension_download", args=[key]
                        ),
                        "unsigned_url": reverse(
                            "publish_extension_download", args=[key]
                        ) + "?unsigned=1",
                        "status_url": reverse(
                            "publish_extension_status", args=[key]
                        ),
                        "guide_url": reverse("publish_guide") + "?guide=1",
                        "extension_version": _extension_versions()["version"],
                    },
                )
                wait_response["Cache-Control"] = "no-store"
                return wait_response

    if key == "firefox":
        filename = "oa-content-bridge-firefox.xpi"
        content_type = "application/x-xpinstall"
    else:
        filename = "oa-content-bridge-chrome.zip"
        content_type = "application/zip"
    response = HttpResponse(data, content_type=content_type)
    response["Content-Disposition"] = 'attachment; filename="%s"' % filename
    response["Cache-Control"] = "no-store"
    if key == "firefox":
        response["X-OA-Extension-Signed"] = "1" if signed else "0"
        if signed:
            response["X-OA-Extension-Cached"] = "1" if cached else "0"
    return response


@login_required
@require_GET
def publish_extension_status(request, browser: str):
    """等待页轮询接口：检查 Firefox 扩展签名缓存与 AMO 状态，不阻塞审核队列。"""
    if not _publish_access(request.user):
        raise PermissionDenied
    key = (browser or "").strip().lower()
    if key != "firefox":
        raise Http404
    data = _build_extension_package(key, request)
    try:
        status = extension_signing.firefox_signing_status(data)
    except extension_signing.SigningError as exc:
        logger.warning("Firefox 扩展签名状态查询失败：%s", str(exc))
        status = {"state": "error", "message": str(exc)}
    state = str(status.get("state") or "pending")
    response = JsonResponse({
        "ok": True,
        "state": state,
        "ready": state == "signed",
        "message": status.get("message", ""),
    })
    response["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------------------ 极简主题管理
def _style_rows() -> list[dict]:
    rows = []
    for style in (
        WeChatStyle.objects.prefetch_related("platforms", "tags")
        .order_by("sortno", "id")
    ):
        is_preset = bool(style.slug)
        rows.append({
            "id": style.id,
            "name": style.name,
            "slug": style.slug or "",
            "is_preset": is_preset,
            "summary": _style_summary(style),
            "description": style.description if is_preset else "",
            "basis": style.basis if is_preset else "",
            "base_label": "预置方案" if is_preset else wechat.PRESETS.get(
                style.base, {}).get("label", style.base),
            "platforms": [p.name for p in style.platforms.all()],
            "tags": [t.name for t in style.tags.all()],
            "sortno": style.sortno,
            "enabled": style.enabled,
        })
    return rows


def _style_summary(style: WeChatStyle) -> str:
    if style.slug:
        meta = wechat_themes.preset_config(style.slug)
        parts = [style.summary or meta.get("summary") or "预置方案"]
        comps = style.components or {}
        if comps:
            parts.append("组件 %d 项" % len(comps))
        return " · ".join(parts)
    parts = []
    if style.tokens:
        parts.append("全局 %d 项" % len(style.tokens))
    elements = getattr(style, "elements", None) or {}
    if elements:
        parts.append("元素 %d 项" % len(elements))
    markers = getattr(style, "markers", None) or {}
    if markers:
        parts.append("标记块 %d 项" % len(markers))
    comps = getattr(style, "components", None) or {}
    if comps:
        parts.append("组件 %d 项" % len(comps))
    return " · ".join(parts) if parts else "跟随基础预置"


def _preview_docs(user) -> list[dict]:
    """主题预览可选稿件：沿用导出权限与稿件可见范围。"""
    if user is None or not rbac.has_perm(user, "docs.export"):
        return []
    if not (rbac.has_perm(user, "docs.view") or rbac.has_perm(user, "search.use")):
        return []
    rows = (
        Doc.objects.filter(doclist.pool_q())
        .filter(scope.filter_q(user))
        .order_by("-id")
        .only("id", "title")[:40]
    )
    return [
        {"id": doc.id, "title": doc.title or ("稿件 #%d" % doc.id)}
        for doc in rows
    ]


_PREVIEW_TITLE = "城市清晨的新闻现场"
_PREVIEW_CONTENT = "\n".join([
    "<p>【导语】清晨的城市刚刚醒来，新闻工作者已经出发。</p>",
    "<h2>第一现场</h2>",
    "<p>【正文】这里是正文内容示例，包含<strong>重点信息</strong>、"
    "<em>强调语气</em>与<mark>高亮标记</mark>，也可以查看"
    "<a href=\"https://example.com\">示例链接</a>。</p>",
    "<p>【同期声】早晨的风很凉，但街道要让大家看着舒心。</p>",
    "<p>【现场声】远处传来车辆驶过的声音。</p>",
    "<h3>更多细节</h3>",
    "<p>第二段正文，用来观察行距与段后间距的变化，以及较长句子的换行效果。</p>",
    "<blockquote><p>这是一段引用内容，用来说明引用块与引用内段落的样式。</p></blockquote>",
    "<ul><li>要点一</li><li>要点二</li></ul>",
    "<ol><li>步骤一</li><li>步骤二</li></ol>",
    "<table><thead><tr><th>项目</th><th>说明</th></tr></thead>"
    "<tbody><tr><td>示例</td><td>表格内容</td></tr></tbody></table>",
    "<p><img src=\"/media/wechat-sample.jpg\" alt=\"示例图片\"></p>",
    "<p>【正文】最后一段正文。</p>",
    "<p>（记者 李明）</p>",
])


def _clean_theme(
    base: str, tokens: dict, elements: dict, markers: dict, components: dict | None = None,
):
    """表单值可能非法；预览/继承值统一按服务端校验后的结果计算。"""
    def _clean(func, raw, default):
        try:
            return func(raw or {})
        except ValueError:
            return default

    slug = wechat.get_preset(base)
    return (
        slug,
        _clean(wechat.validate_tokens, tokens, {}),
        _clean(wechat.validate_elements, elements, {}),
        _clean(wechat.validate_markers, markers, {}),
        _clean(
            wechat.validate_components,
            components if components else None,
            wechat.default_components(),
        ),
        wechat_themes.preset_styles(slug),
    )


def _marker_size_options() -> list[dict]:
    return [
        {"value": value, "label": label}
        for value, label in wechat.TOKEN_SPECS["body_size"]["options"]
    ]


def _marker_variant_options() -> list[dict]:
    return [{"value": value, "label": label} for value, label in wechat.MARKER_VARIANTS]


def _token_groups(
    base: str, values: dict, *, base_styles: dict | None = None
) -> list[dict]:
    base_values = wechat.token_base_values(base, base_styles=base_styles)
    groups: list[dict] = []
    for title, keys in wechat.TOKEN_GROUPS:
        tokens: list[dict] = []
        for key in keys:
            spec = wechat.TOKEN_SPECS[key]
            base_value = base_values.get(key, "")
            raw = str((values or {}).get(key, "") or "").strip()
            placeholder = (
                "跟随预设（%s）" % base_value if base_value else "跟随预设"
            )
            item = {
                "key": key,
                "label": spec["label"],
                "kind": spec["kind"],
                "value": raw,
                "base_value": base_value,
                "placeholder": placeholder,
                "state_text": "已覆盖" if raw else "跟随预设",
                "options": [],
                "swatch": "",
            }
            if spec["kind"] == "select":
                pairs = [("", placeholder)]
                pairs.extend(spec["options"])
                if raw and raw not in {pair[0] for pair in pairs}:
                    pairs.append((raw, raw))
                item["options"] = [
                    {"value": value, "label": label} for value, label in pairs
                ]
            else:
                item["swatch"] = (
                    raw if _HEX_COLOR.fullmatch(raw)
                    else (base_value if _HEX_COLOR.fullmatch(base_value) else "#333333")
                )
            tokens.append(item)
        groups.append({"title": title, "tokens": tokens})
    return groups


def _preview_content(markers: dict) -> str:
    """示例稿件；为自定义关键词追加可预览的标记段落。"""
    content = _PREVIEW_CONTENT
    builtins = set(semantic_rules.label_keywords())
    extras = [keyword for keyword in markers if keyword not in builtins]
    if extras:
        lines = content.splitlines()
        lines[-1:-1] = [
            "<p>【%s】这是关键词「%s」的标记块预览。</p>" % (
                html.escape(keyword, quote=False),
                html.escape(keyword, quote=False),
            )
            for keyword in extras
        ]
        content = "\n".join(lines)
    return content


def _preview_html(
    base: str, tokens: dict, elements: dict, markers: dict,
    components: dict | None = None,
) -> str:
    try:
        clean_tokens = wechat.validate_tokens(tokens or {})
    except ValueError:
        clean_tokens = {}
    try:
        clean_elements = wechat.validate_elements(elements or {})
    except ValueError:
        clean_elements = {}
    try:
        clean_markers = wechat.validate_markers(markers or {})
    except ValueError:
        clean_markers = {}
    try:
        clean_components = (
            wechat.validate_components(components)
            if components else wechat.default_components()
        )
    except ValueError:
        clean_components = wechat.default_components()
    slug = wechat.get_preset(base)
    return wechat.render_preview(
        _PREVIEW_TITLE,
        _preview_content(clean_markers),
        slug,
        tokens=clean_tokens,
        elements=clean_elements,
        markers=clean_markers,
        base_styles=wechat_themes.preset_styles(slug),
        components=clean_components,
        strip_markers=True,
    )["html"]


def _blank_form(base: str | None = None) -> dict:
    slug = base if base in wechat.PRESETS else wechat.DEFAULT_PRESET
    return {
        "id": "",
        "name": "",
        "base": slug,
        "slug": "",
        "is_preset": False,
        "description": "",
        "basis": "",
        "summary": "",
        "sortno": 0,
        "enabled": True,
        "platforms": [],
        "tags": [],
        "tokens": {},
        "elements": {},
        "markers": {},
        "components": wechat.default_components(),
    }


def _style_form(style: WeChatStyle) -> dict:
    is_preset = bool(style.slug)
    base = style.slug if is_preset else wechat.get_preset(style.base)
    raw_components = getattr(style, "components", None) or {}
    if raw_components:
        try:
            components = wechat.validate_components(raw_components)
        except ValueError:
            components = wechat.default_components()
    elif is_preset:
        components = wechat.default_components()
    else:
        components = wechat_themes.preset_config(base)["components"]
    return {
        "id": style.id,
        "name": style.name,
        "base": base,
        "slug": style.slug or "",
        "is_preset": is_preset,
        "description": style.description or "",
        "basis": style.basis or "",
        "summary": style.summary or "",
        "sortno": style.sortno,
        "enabled": style.enabled,
        "platforms": list(style.platforms.values_list("code", flat=True)),
        "tags": list(style.tags.values_list("id", flat=True)),
        "tokens": style.tokens or {},
        "elements": getattr(style, "elements", None) or {},
        "markers": getattr(style, "markers", None) or {},
        "components": components,
    }


def _parse_style_post(request) -> tuple[dict, dict, dict, dict, dict, list, list, str]:
    errors: list[str] = []
    name = (request.POST.get("name") or "").strip()
    base = (request.POST.get("base") or "").strip()
    raw_sortno = (request.POST.get("sortno") or "0").strip()
    enabled = request.POST.get("enabled") == "1"
    description = (request.POST.get("description") or "").strip()
    basis = (request.POST.get("basis") or "").strip()
    summary = (request.POST.get("summary") or "").strip()
    codes = [c for c in request.POST.getlist("platforms") if c]
    raw_tags = [t for t in request.POST.getlist("tags") if t]
    raw_tokens = _post_tokens(request)
    raw_elements = _post_elements(request)
    raw_markers = _post_markers(request)
    raw_components = _post_components(request)

    if not name:
        errors.append("主题名称不能为空。")
    elif len(name) > 60:
        errors.append("主题名称不能超过 60 字。")
    for label, value in (("说明", description), ("依据", basis), ("摘要", summary)):
        if len(value) > 200:
            errors.append("%s不能超过 200 字。" % label)
    if base not in wechat.PRESETS:
        errors.append("基础预设不存在。")
    try:
        sortno = int(raw_sortno or "0")
    except ValueError:
        errors.append("排序号需为整数。")
        sortno = 0
    if not 0 <= sortno <= 9999:
        errors.append("排序号需在 0–9999 之间。")

    platforms = []
    if codes:
        platforms = list(Platform.objects.filter(code__in=codes))
        if len({p.code for p in platforms}) != len(set(codes)):
            errors.append("所选平台不存在。")
    tags = []
    if raw_tags:
        tag_ids = []
        for value in raw_tags:
            try:
                tag_ids.append(int(value))
            except ValueError:
                errors.append("所选标签无效。")
                break
        if not errors:
            tags = list(Tag.objects.filter(pk__in=tag_ids, kind__in=(2, 3)))
            if len(tags) != len(set(tag_ids)):
                errors.append("所选标签无效。")

    tokens: dict[str, str] = {}
    try:
        tokens = wechat.validate_tokens(raw_tokens)
    except ValueError as exc:
        errors.append(str(exc))
    elements: dict[str, dict] = {}
    try:
        elements = wechat.validate_elements(raw_elements)
    except ValueError as exc:
        errors.append(str(exc))
    markers: dict[str, dict] = {}
    try:
        markers = wechat.validate_markers(raw_markers)
    except ValueError as exc:
        errors.append(str(exc))
    components: dict = wechat.default_components()
    try:
        components = wechat.validate_components(raw_components)
    except ValueError as exc:
        errors.append(str(exc))

    tag_ids: list[int] = []
    for value in raw_tags:
        try:
            tag_ids.append(int(value))
        except ValueError:
            break

    form = {
        "id": to_int(request.POST.get("style_id"), 0) or "",
        "name": name,
        "base": base if base in wechat.PRESETS else wechat.DEFAULT_PRESET,
        "slug": "",
        "is_preset": False,
        "description": description,
        "basis": basis,
        "summary": summary,
        "sortno": sortno,
        "enabled": enabled,
        "platforms": codes,
        "tags": tag_ids if not errors else raw_tags,
        "tokens": raw_tokens,
        "elements": raw_elements,
        "markers": raw_markers,
        "components": raw_components,
    }
    return form, tokens, elements, markers, components, platforms, tags, "；".join(errors)


def _marker_rows(
    base: str, tokens: dict, elements: dict, markers: dict, *,
    base_styles: dict | None = None, components: dict | None = None,
) -> list[dict]:
    try:
        defaults = wechat.marker_defaults(
            base, tokens, elements, base_styles=base_styles, components=components
        )
    except ValueError:
        try:
            defaults = wechat.marker_defaults(
                base, {}, {}, base_styles=base_styles, components=components
            )
        except ValueError:
            defaults = {"background": "#f7f8fa", "accent": "", "text_color": "#333333",
                        "font_size": "16px", "radius": ""}
    size_options = [{"value": "", "label": "继承正文（%s）" % defaults["font_size"]}]
    size_options.extend(
        {"value": value, "label": label}
        for value, label in wechat.TOKEN_SPECS["body_size"]["options"]
    )
    label_keywords = set(semantic_rules.label_keywords())
    keywords = list(semantic_rules.label_keywords())
    keywords.extend(
        keyword for keyword in (markers or {}) if keyword not in label_keywords
    )
    rows: list[dict] = []
    for keyword in keywords:
        cfg = (markers or {}).get(keyword) or {}
        variant = str(cfg.get("variant") or "inherit")
        background = str(cfg.get("background") or "")
        accent = str(cfg.get("accent") or "")
        font_size = str(cfg.get("font_size") or "")
        text_color = str(cfg.get("text_color") or "")
        rows.append({
            "keyword": keyword,
            "removable": keyword not in label_keywords,
            "variant": variant,
            "background": background,
            "accent": accent,
            "font_size": font_size,
            "text_color": text_color,
            "bold": bool(cfg.get("bold")),
            "background_placeholder": "跟随主题（%s）" % defaults["background"],
            "accent_placeholder": "跟随主题（%s）" % defaults["accent"],
            "text_color_placeholder": "跟随主题（%s）" % defaults["text_color"],
            "background_swatch": background if _HEX_COLOR.fullmatch(background) else defaults["background"],
            "accent_swatch": accent if _HEX_COLOR.fullmatch(accent) else defaults["accent"],
            "text_color_swatch": text_color if _HEX_COLOR.fullmatch(text_color) else defaults["text_color"],
            "variant_options": [
                {"value": value, "label": label} for value, label in wechat.MARKER_VARIANTS
            ],
            "font_size_options": size_options,
        })
    return rows


def _element_groups(
    base: str, tokens: dict, elements: dict, *,
    base_styles: dict | None = None, components: dict | None = None,
) -> list[dict]:
    try:
        inherited = wechat.element_defaults(
            base, tokens, base_styles=base_styles, components=components
        )
    except ValueError:
        inherited = wechat.element_defaults(base, {}, base_styles=base_styles)
    groups: list[dict] = []
    for title, keys in wechat.ELEMENT_GROUPS:
        items: list[dict] = []
        for key in keys:
            spec = wechat.ELEMENT_SPECS[key]
            current = (elements or {}).get(key) or {}
            props: list[dict] = []
            for prop in wechat.ELEMENT_ALLOWED_PROPS.get(key, ()):
                pspec = wechat.ELEMENT_PROP_SPECS[prop]
                value = str(current.get(prop) or "")
                base_value = str(inherited.get(key, {}).get(prop) or "")
                placeholder = "继承（%s）" % base_value if base_value else "继承"
                item = {
                    "name": "element_%s_%s" % (key, prop),
                    "prop": prop,
                    "label": pspec["label"],
                    "kind": pspec["kind"],
                    "value": value if pspec["kind"] == "select" else value,
                    "base_value": base_value,
                    "placeholder": placeholder,
                    "options": [],
                    "swatch": "",
                }
                if pspec["kind"] == "select":
                    pairs = [("", placeholder)]
                    pairs.extend(pspec["options"])
                    item["options"] = [
                        {"value": option_value, "label": option_label}
                        for option_value, option_label in pairs
                    ]
                else:
                    item["swatch"] = (
                        value if _HEX_COLOR.fullmatch(value)
                        else (base_value if _HEX_COLOR.fullmatch(base_value) else "#333333")
                    )
                props.append(item)
            items.append({
                "key": key,
                "label": spec["label"],
                "props": props,
                "has_override": bool(current),
            })
        groups.append({"title": title, "elements": items})
    return groups


def _component_fields(components: dict) -> list[dict]:
    fields: list[dict] = []
    for key in wechat.COMPONENT_ORDER:
        spec = wechat.COMPONENT_SPECS[key]
        value = (components or {}).get(key)
        if spec["kind"] == "table":
            table = value if isinstance(value, dict) else {}
            fields.append({
                "key": "table",
                "label": spec["label"],
                "kind": "table",
                "variant": str(table.get("variant") or "bordered"),
                "wrap": int(table.get("wrap") or 0),
                "variants": [
                    {"value": item[0], "label": item[1]} for item in spec["variants"]
                ],
            })
        else:
            fields.append({
                "key": key,
                "label": spec["label"],
                "kind": "enum",
                "value": str(value or wechat.COMPONENT_DEFAULTS[key]),
                "options": [
                    {"value": item[0], "label": item[1]} for item in spec["options"]
                ],
            })
    return fields


def _style_admin_context(
    form: dict, message: str = "", tone: str = "", editing: bool = False,
    *, user=None,
) -> dict:
    presets = wechat_themes.preset_options()
    context = {
        "message": message,
        "tone": tone,
        "flash_tone": tone or "success",
        "flash_icon": "bi-x-circle" if tone == "danger" else "bi-check-circle",
        "editing": editing,
        "form": form,
        "platforms": Platform.objects.order_by("code"),
        "tags": Tag.objects.filter(kind__in=(2, 3)).order_by("kind", "id"),
        "base_options": [
            {"slug": item["slug"], "label": item["label"]} for item in presets
        ],
        "base_meta": {
            item["slug"]: {
                "label": item["label"],
                "description": item.get("description", ""),
                "basis": item.get("basis", ""),
                "summary": item.get("summary", ""),
            }
            for item in presets
        },
        "component_fields": _component_fields(form.get("components") or {}),
    }
    if editing:
        base, tokens, elements, markers, components, base_styles = _clean_theme(
            form["base"], form["tokens"], form.get("elements") or {},
            form.get("markers") or {}, form.get("components"))
        context["preset_meta"] = context["base_meta"][base]
        context["token_groups"] = _token_groups(
            base, form["tokens"], base_styles=base_styles)
        context["element_groups"] = _element_groups(
            base, tokens, form.get("elements") or {},
            base_styles=base_styles, components=components)
        context["marker_rows"] = _marker_rows(
            base, tokens, elements, form.get("markers") or {},
            base_styles=base_styles, components=components)
        context["preview_html"] = _preview_html(
            base, tokens, elements, markers, components)
        context["token_bases"] = {
            item["slug"]: wechat.token_base_values(
                item["slug"], base_styles=item["base_styles"])
            for item in presets
        }
        # 继承值只由服务端计算：前端不再自行推算 token/元素级联。
        context["element_base"] = wechat.element_defaults(
            base, tokens, base_styles=base_styles, components=components)
        context["marker_base"] = wechat.marker_defaults(
            base, tokens, elements, base_styles=base_styles, components=components)
        context["marker_variants"] = _marker_variant_options()
        context["marker_sizes"] = _marker_size_options()
        context["preview_docs"] = _preview_docs(user)
        context["component_fields"] = _component_fields(components)
    else:
        context["styles"] = _style_rows()
        context["builtin_themes"] = [
            {
                "slug": item["slug"],
                "label": item["label"],
                "description": item.get("description", ""),
                "basis": item.get("basis", ""),
                "summary": item.get("summary", ""),
            }
            for item in presets
        ]
    return context


@login_required
@require_http_methods(["GET", "POST"])
def publish_styles(request):
    """公众号主题管理：新建、编辑、启停与删除。"""
    require_perm(request, "templates.manage", raise_exception=True)
    user = request.user

    if request.method == "POST":
        action = (request.POST.get("action") or "save").strip()
        if action in ("delete", "toggle", "reset_preset"):
            style_id = to_int(request.POST.get("style_id"), 0)
            style = WeChatStyle.objects.filter(pk=style_id).first()
            if style is None:
                return redirect(reverse("publish_styles") + "?msg=missing")
            if action == "delete":
                if style.slug:
                    return redirect(reverse("publish_styles") + "?msg=preset_locked")
                name = style.name
                style.delete()
                syslog.log_event(
                    actor=user, category="resource", action="wechat_style_delete",
                    summary="删除公众号主题：%s" % name,
                    target_type="wechat_style", target_id=style_id, target_label=name,
                )
                return redirect(reverse("publish_styles") + "?msg=deleted")
            if action == "reset_preset":
                if not style.slug or style.slug not in wechat.PRESETS:
                    return redirect(reverse("publish_styles") + "?msg=missing")
                seed = wechat.PRESETS[style.slug]
                now = datetime.now()
                style.tokens = {}
                style.elements = {}
                style.markers = {}
                style.components = wechat.default_components()
                style.styles = {key: seed.get(key, "") for key in wechat.STYLE_KEYS}
                style.description = seed.get("description", "")
                style.basis = seed.get("basis", "")
                style.summary = seed.get("summary", "")
                style.base = style.slug
                style.enabled = True
                label = seed.get("label", style.slug)
                if not WeChatStyle.objects.filter(name=label).exclude(pk=style.pk).exists():
                    style.name = label
                style.updated_at = now
                style.save()
                syslog.log_event(
                    actor=user, category="resource", action="wechat_style_reset",
                    summary="恢复预置主题默认：%s" % style.name,
                    target_type="wechat_style", target_id=style.id, target_label=style.name,
                )
                return redirect(reverse("publish_styles") + "?msg=reset")
            style.enabled = not style.enabled
            style.updated_at = datetime.now()
            style.save(update_fields=["enabled", "updated_at"])
            syslog.log_event(
                actor=user, category="resource", action="wechat_style_toggle",
                summary="%s公众号主题：%s" % ("启用" if style.enabled else "停用", style.name),
                target_type="wechat_style", target_id=style.id, target_label=style.name,
            )
            return redirect(reverse("publish_styles") + "?msg=toggled")

        form, tokens, elements, markers, components, platforms, tags, error = (
            _parse_style_post(request)
        )
        style_id = form["id"]
        existing = WeChatStyle.objects.filter(pk=style_id).first() if style_id else None
        if style_id and existing is None:
            error = "主题不存在。"
            form["id"] = ""
        if existing is not None and existing.slug:
            form["base"] = existing.slug
            form["slug"] = existing.slug
            form["is_preset"] = True
            for field in ("description", "basis", "summary"):
                if field not in request.POST:
                    form[field] = getattr(existing, field) or ""
        if not error and WeChatStyle.objects.filter(name=form["name"]).exclude(pk=style_id or 0).exists():
            error = "主题名称已存在。"
        if not error:
            now = datetime.now()
            try:
                with transaction.atomic():
                    if existing is None:
                        style = WeChatStyle.objects.create(
                            name=form["name"], base=form["base"], tokens=tokens,
                            elements=elements, markers=markers, components=components,
                            description=form["description"], basis=form["basis"],
                            summary=form["summary"], enabled=form["enabled"],
                            sortno=form["sortno"], created_at=now, updated_at=now,
                        )
                        action_name = "新增"
                    else:
                        style = existing
                        style.name = form["name"]
                        style.base = form["base"]
                        style.tokens = tokens
                        style.elements = elements
                        style.markers = markers
                        style.components = components
                        style.description = form["description"]
                        style.basis = form["basis"]
                        style.summary = form["summary"]
                        style.enabled = form["enabled"]
                        style.sortno = form["sortno"]
                        style.updated_at = now
                        style.save()
                        action_name = "修改"
                    style.platforms.set(platforms)
                    style.tags.set(tags)
            except IntegrityError:
                error = "主题保存失败，请检查名称是否重复。"
            else:
                syslog.log_event(
                    actor=user, category="resource", action="wechat_style_save",
                    summary="%s编发主题：%s" % (action_name, style.name),
                    target_type="wechat_style", target_id=style.id, target_label=style.name,
                )
                return redirect(reverse("publish_styles") + "?msg=saved")

        return render(
            request, "publish/styles.html",
            _style_admin_context(form, error, "danger" if error else "", True, user=user),
        )

    raw_msg = (request.GET.get("msg") or "").strip()
    msg = STYLE_MESSAGES.get(raw_msg, "")
    raw_copy = (request.GET.get("copy") or "").strip()
    if raw_copy:
        style_id = to_int(raw_copy, 0)
        style = WeChatStyle.objects.filter(pk=style_id).first() if style_id else None
        if style is None:
            return render(
                request, "publish/styles.html",
                _style_admin_context(_blank_form(), "主题不存在。", "danger", False, user=user),
            )
        form = _style_form(style)
        form["id"] = ""
        form["slug"] = ""
        form["is_preset"] = False
        form["name"] = style.name[:56] + "（副本）"
        form["enabled"] = False
        return render(
            request, "publish/styles.html",
            _style_admin_context(form, "已复制为新主题草稿，保存后生效。", "", True, user=user),
        )
    raw_edit = (request.GET.get("edit") or "").strip()
    if raw_edit == "new":
        requested_base = (request.GET.get("base") or "").strip()
        preset_base = requested_base if requested_base in wechat.PRESETS else None
        form = _blank_form(preset_base)
        if preset_base:
            form["name"] = "%s（自定义）" % wechat_themes.preset_config(preset_base)["label"]
        return render(
            request, "publish/styles.html",
            _style_admin_context(form, msg, "", True, user=user),
        )
    if raw_edit:
        style_id = to_int(raw_edit, 0)
        style = WeChatStyle.objects.filter(pk=style_id).first() if style_id else None
        if style is None:
            return render(
                request, "publish/styles.html",
                _style_admin_context(_blank_form(), "主题不存在。", "danger", False, user=user),
            )
        return render(
            request, "publish/styles.html",
            _style_admin_context(_style_form(style), msg, "", True, user=user),
        )
    if raw_msg == "missing":
        msg = "主题不存在。"
    return render(
        request, "publish/styles.html",
        _style_admin_context(
            _blank_form(), msg, "danger" if raw_msg == "missing" else "", False, user=user,
        ),
    )


@login_required
@require_POST
def publish_style_preview(request):
    """按当前主题表单参数渲染示例或真实稿件，不写库。"""
    require_perm(request, "templates.manage", raise_exception=True)
    base = (request.POST.get("base") or "").strip()
    if base not in wechat.PRESETS:
        base = wechat.DEFAULT_PRESET
    raw_tokens = _post_tokens(request)
    try:
        tokens = wechat.validate_tokens(raw_tokens)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    raw_elements = _post_elements(request)
    try:
        elements = wechat.validate_elements(raw_elements)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    raw_markers = _post_markers(request)
    try:
        markers = wechat.validate_markers(raw_markers)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    try:
        components = wechat.validate_components(_post_components(request))
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    base_styles = wechat_themes.preset_styles(base)
    doc_id = to_int(request.POST.get("doc_id"), 0)
    if doc_id:
        if not rbac.has_perm(request.user, "docs.export"):
            return JsonResponse({"error": "无权预览该稿件。"}, status=403)
        doc = (
            Doc.objects.filter(pk=doc_id)
            .filter(doclist.pool_q())
            .filter(scope.filter_q(request.user))
            .only("id", "title", "content")
            .first()
        )
        if doc is None or not scope.can_read(request.user, doc):
            return JsonResponse({"error": "稿件不存在或无权访问。"}, status=404)
        title = doc.title or ""
        content = htmlsan.clean(doc.content or "")
    else:
        title = _PREVIEW_TITLE
        content = _preview_content(markers)
    result = wechat.render_preview(
        title, content, base, tokens=tokens, elements=elements,
        markers=markers, base_styles=base_styles, components=components,
        strip_markers=True,
    )
    response = JsonResponse({
        "html": result["html"],
        # 继承值随预览一并回传，前端只负责展示，不再自行推算级联。
        "element_base": wechat.element_defaults(
            base, tokens, base_styles=base_styles, components=components
        ),
        "marker_base": wechat.marker_defaults(
            base, tokens, elements, base_styles=base_styles, components=components
        ),
        "components": components,
    })
    response["Cache-Control"] = "no-store"
    return response
