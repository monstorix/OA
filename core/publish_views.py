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
from core.models import Doc, WeChatStyle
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



@login_required
@require_http_methods(["GET", "POST"])
def publish_styles(request):
    """公众号主题管理列表：启停、恢复预置默认与删除；新建/编辑由主题设计器完成。"""
    require_perm(request, "templates.manage", raise_exception=True)
    user = request.user

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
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
        if action == "toggle":
            style.enabled = not style.enabled
            style.updated_at = datetime.now()
            style.save(update_fields=["enabled", "updated_at"])
            syslog.log_event(
                actor=user, category="resource", action="wechat_style_toggle",
                summary="%s公众号主题：%s" % ("启用" if style.enabled else "停用", style.name),
                target_type="wechat_style", target_id=style.id, target_label=style.name,
            )
            return redirect(reverse("publish_styles") + "?msg=toggled")
        return redirect(reverse("publish_styles"))

    raw_msg = (request.GET.get("msg") or "").strip()
    msg = STYLE_MESSAGES.get(raw_msg, "")
    if raw_msg == "missing":
        msg = "主题不存在。"
    tone = "danger" if raw_msg == "missing" else ""
    presets = wechat_themes.preset_options()
    context = {
        "message": msg,
        "flash_tone": tone or "success",
        "flash_icon": "bi-x-circle" if tone == "danger" else "bi-check-circle",
        "styles": _style_rows(),
        "builtin_themes": [
            {
                "slug": item["slug"],
                "label": item["label"],
                "description": item.get("description", ""),
                "basis": item.get("basis", ""),
                "summary": item.get("summary", ""),
            }
            for item in presets
        ],
    }
    return render(request, "publish/styles.html", context)
