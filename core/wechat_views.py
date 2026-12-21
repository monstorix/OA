"""公众号排版：主题管理、扩展安装指引与扩展包下载。

产品边界：
- OA 只负责内容供给、主题治理、服务端渲染 API 与扩展分发；不再提供第二套排版工作台；
- 实际排版在公众号编辑器内由内部浏览器扩展完成（搜索稿件、套主题、插入标题/正文）；
- 主题只支持内置基础配方 + 6 项全局参数，不开放 CSS 槽位；
- 扩展下载包按当前站点地址补齐 host_permissions，便于内网多域名部署。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core import doclist, htmlsan, rbac, scope, syslog
from core.common import to_int
from core.decorators import require_perm
from core.models import Doc, Platform, Tag, WeChatStyle
from core.output import wechat

STYLE_MESSAGES = {
    "saved": "主题已保存。",
    "deleted": "主题已删除。",
    "toggled": "主题启用状态已更新。",
}
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$")

# 扩展源目录与需要打进安装包的公共文件（manifest 由代码按浏览器选择并补齐 host_permissions）。
_EXTENSION_DIR = Path(settings.BASE_DIR) / "extensions" / "wechat-bridge"
_EXTENSION_FILES = (
    "panel.html", "panel.css", "panel.js", "page-bridge.js",
    "wechat-content.js", "background.js",
)


# ------------------------------------------------------------------ 扩展分发
def _extension_origin(request) -> str:
    parsed = urlparse(request.build_absolute_uri("/"))
    if parsed.scheme and parsed.netloc:
        return "%s://%s" % (parsed.scheme, parsed.netloc)
    return ""


def _patched_manifest(path: Path, request) -> bytes:
    """按当前站点地址补齐 host_permissions，避免换域名后扩展无法访问 OA。"""
    manifest = json.loads(path.read_text(encoding="utf-8"))
    origin = _extension_origin(request)
    if origin:
        host = urlparse(origin).netloc
        hosts = list(manifest.get("host_permissions") or [])
        for scheme in ("http", "https"):
            pattern = "%s://%s/*" % (scheme, host)
            if pattern not in hosts:
                hosts.append(pattern)
        manifest["host_permissions"] = hosts
    return json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")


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
                archive.write(path, name)
        archive.writestr("manifest.json", _patched_manifest(manifest_path, request))
        readme = _EXTENSION_DIR / "README.md"
        if readme.is_file():
            archive.write(readme, "README.md")
    return buffer.getvalue()


@login_required
@require_GET
def wechat_guide(request):
    """公众号排版入口：扩展安装与使用指引；主题管理按权限单独入口。"""
    return render(request, "wechat/guide.html", {
        "oa_origin": _extension_origin(request) or request.get_host(),
        "can_manage_styles": rbac.has_perm(request.user, "templates.manage"),
        "can_manage_tokens": rbac.has_perm(request.user, "api.manage"),
        "downloads": [
            {
                "browser": "firefox",
                "label": "Firefox 扩展（XPI）",
                "hint": "Firefox 128+；可临时载入或按内部策略签名分发",
                "url": reverse("wechat_extension_download", args=["firefox"]),
            },
            {
                "browser": "chrome",
                "label": "Chrome / Edge 扩展（ZIP）",
                "hint": "Chrome 111+；解压后以「加载已解压的扩展程序」载入",
                "url": reverse("wechat_extension_download", args=["chrome"]),
            },
        ],
    })


@login_required
@require_GET
def wechat_extension_download(request, browser: str):
    """按浏览器打包扩展安装文件（内存生成，不落地构建产物）。"""
    key = (browser or "").strip().lower()
    if key not in ("firefox", "chrome"):
        raise Http404
    data = _build_extension_package(key, request)
    if key == "firefox":
        filename = "oa-wechat-bridge-firefox.xpi"
        content_type = "application/x-xpinstall"
    else:
        filename = "oa-wechat-bridge-chrome.zip"
        content_type = "application/zip"
    response = HttpResponse(data, content_type=content_type)
    response["Content-Disposition"] = 'attachment; filename="%s"' % filename
    response["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------------------ 极简主题管理
def _style_rows() -> list[dict]:
    rows = []
    for style in (
        WeChatStyle.objects.prefetch_related("platforms", "tags")
        .order_by("sortno", "id")
    ):
        rows.append({
            "id": style.id,
            "name": style.name,
            "summary": _style_summary(style),
            "base_label": wechat.PRESETS.get(style.base, {}).get("label", style.base),
            "platforms": [p.name for p in style.platforms.all()],
            "tags": [t.name for t in style.tags.all()],
            "sortno": style.sortno,
            "enabled": style.enabled,
        })
    return rows


def _style_summary(style: WeChatStyle) -> str:
    count = len(style.tokens or {})
    return "全局 %d 项" % count if count else "使用基础预设"


def _preview_docs(user) -> list[dict]:
    """主题预览可选稿件：沿用导出权限与稿件可见范围。"""
    if user is None or not rbac.has_perm(user, "docs.export"):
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


def _token_groups(base: str, values: dict) -> list[dict]:
    base_values = wechat.token_base_values(base)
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


def _preview_html(base: str, tokens: dict) -> str:
    try:
        clean_tokens = wechat.validate_tokens(tokens or {})
    except ValueError:
        clean_tokens = {}
    return wechat.render_preview(
        _PREVIEW_TITLE,
        _PREVIEW_CONTENT,
        wechat.get_preset(base),
        tokens=clean_tokens,
        strip_markers=True,
    )["html"]


def _blank_form() -> dict:
    return {
        "id": "",
        "name": "",
        "base": wechat.DEFAULT_PRESET,
        "sortno": 0,
        "enabled": True,
        "platforms": [],
        "tags": [],
        "tokens": {},
    }


def _style_form(style: WeChatStyle) -> dict:
    return {
        "id": style.id,
        "name": style.name,
        "base": wechat.get_preset(style.base),
        "sortno": style.sortno,
        "enabled": style.enabled,
        "platforms": list(style.platforms.values_list("code", flat=True)),
        "tags": list(style.tags.values_list("id", flat=True)),
        "tokens": style.tokens or {},
    }


def _parse_style_post(request) -> tuple[dict, dict, list, list, str]:
    errors: list[str] = []
    name = (request.POST.get("name") or "").strip()
    base = (request.POST.get("base") or "").strip()
    raw_sortno = (request.POST.get("sortno") or "0").strip()
    enabled = request.POST.get("enabled") == "1"
    codes = [c for c in request.POST.getlist("platforms") if c]
    raw_tags = [t for t in request.POST.getlist("tags") if t]
    raw_tokens = {}
    for key in wechat.TOKEN_ORDER:
        value = (request.POST.get("token_" + key) or "").strip()
        if value:
            raw_tokens[key] = value

    if not name:
        errors.append("主题名称不能为空。")
    elif len(name) > 60:
        errors.append("主题名称不能超过 60 字。")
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

    form = {
        "id": to_int(request.POST.get("style_id"), 0) or "",
        "name": name,
        "base": base if base in wechat.PRESETS else wechat.DEFAULT_PRESET,
        "sortno": sortno,
        "enabled": enabled,
        "platforms": codes,
        "tags": [int(value) for value in raw_tags if value.isdigit()],
        "tokens": raw_tokens,
    }
    return form, tokens, platforms, tags, "；".join(errors)


def _style_admin_context(
    form: dict, message: str = "", tone: str = "", editing: bool = False,
    *, user=None,
) -> dict:
    context = {
        "message": message,
        "tone": tone,
        "editing": editing,
        "form": form,
        "platforms": Platform.objects.order_by("code"),
        "tags": Tag.objects.filter(kind__in=(2, 3)).order_by("kind", "id"),
        "base_options": [
            {"slug": slug, "label": data["label"]}
            for slug, data in wechat.PRESETS.items()
        ],
    }
    if editing:
        context["token_groups"] = _token_groups(form["base"], form["tokens"])
        context["preview_html"] = _preview_html(form["base"], form["tokens"])
        context["token_bases"] = {
            slug: wechat.token_base_values(slug) for slug in wechat.PRESETS
        }
        context["preview_docs"] = _preview_docs(user)
    else:
        context["styles"] = _style_rows()
        context["builtin_themes"] = [
            {"slug": slug, "label": data["label"], "description": data.get("description", "")}
            for slug, data in wechat.PRESETS.items()
        ]
    return context


@login_required
@require_http_methods(["GET", "POST"])
def wechat_styles(request):
    """极简主题管理：新建、编辑、启停与删除；不提供组件 CSS 槽位。"""
    require_perm(request, "templates.manage", raise_exception=True)
    user = request.user

    if request.method == "POST":
        action = (request.POST.get("action") or "save").strip()
        if action in ("delete", "toggle"):
            style_id = to_int(request.POST.get("style_id"), 0)
            style = WeChatStyle.objects.filter(pk=style_id).first()
            if style is None:
                return redirect(reverse("wechat_styles") + "?msg=missing")
            if action == "delete":
                name = style.name
                style.delete()
                syslog.log_event(
                    actor=user, category="resource", action="wechat_style_delete",
                    summary="删除公众号主题：%s" % name,
                    target_type="wechat_style", target_id=style_id, target_label=name,
                )
                return redirect(reverse("wechat_styles") + "?msg=deleted")
            style.enabled = not style.enabled
            style.updated_at = datetime.now()
            style.save(update_fields=["enabled", "updated_at"])
            syslog.log_event(
                actor=user, category="resource", action="wechat_style_toggle",
                summary="%s公众号主题：%s" % ("启用" if style.enabled else "停用", style.name),
                target_type="wechat_style", target_id=style.id, target_label=style.name,
            )
            return redirect(reverse("wechat_styles") + "?msg=toggled")

        form, tokens, platforms, tags, error = _parse_style_post(request)
        style_id = form["id"]
        existing = WeChatStyle.objects.filter(pk=style_id).first() if style_id else None
        if style_id and existing is None:
            error = "主题不存在。"
            form["id"] = ""
        if not error and WeChatStyle.objects.filter(name=form["name"]).exclude(pk=style_id or 0).exists():
            error = "主题名称已存在。"
        if not error:
            now = datetime.now()
            try:
                with transaction.atomic():
                    if existing is None:
                        style = WeChatStyle.objects.create(
                            name=form["name"], base=form["base"], tokens=tokens,
                            enabled=form["enabled"], sortno=form["sortno"],
                            created_at=now, updated_at=now,
                        )
                        action_name = "新增"
                    else:
                        style = existing
                        style.name = form["name"]
                        style.base = form["base"]
                        style.tokens = tokens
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
                    summary="%s公众号主题：%s" % (action_name, style.name),
                    target_type="wechat_style", target_id=style.id, target_label=style.name,
                )
                return redirect(reverse("wechat_styles") + "?msg=saved")

        return render(
            request, "wechat/styles.html",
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
                request, "wechat/styles.html",
                _style_admin_context(_blank_form(), "主题不存在。", "danger", False, user=user),
            )
        form = _style_form(style)
        form["id"] = ""
        form["name"] = (style.name + "（副本）")[:60]
        form["enabled"] = False
        return render(
            request, "wechat/styles.html",
            _style_admin_context(form, "已复制为新主题草稿，保存后生效。", "", True, user=user),
        )
    raw_edit = (request.GET.get("edit") or "").strip()
    if raw_edit == "new":
        return render(
            request, "wechat/styles.html",
            _style_admin_context(_blank_form(), msg, "", True, user=user),
        )
    if raw_edit:
        style_id = to_int(raw_edit, 0)
        style = WeChatStyle.objects.filter(pk=style_id).first() if style_id else None
        if style is None:
            return render(
                request, "wechat/styles.html",
                _style_admin_context(_blank_form(), "主题不存在。", "danger", False, user=user),
            )
        return render(
            request, "wechat/styles.html",
            _style_admin_context(_style_form(style), msg, "", True, user=user),
        )
    if raw_msg == "missing":
        msg = "主题不存在。"
    return render(
        request, "wechat/styles.html",
        _style_admin_context(
            _blank_form(), msg, "danger" if raw_msg == "missing" else "", False, user=user,
        ),
    )


@login_required
@require_POST
def wechat_style_preview(request):
    """按当前主题表单的 6 项参数渲染示例或真实稿件，不写库。"""
    require_perm(request, "templates.manage", raise_exception=True)
    base = (request.POST.get("base") or "").strip()
    if base not in wechat.PRESETS:
        base = wechat.DEFAULT_PRESET
    raw_tokens = {}
    for key in wechat.TOKEN_ORDER:
        value = (request.POST.get("token_" + key) or "").strip()
        if value:
            raw_tokens[key] = value
    try:
        tokens = wechat.validate_tokens(raw_tokens)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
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
        content = _PREVIEW_CONTENT
    result = wechat.render_preview(
        title, content, base, tokens=tokens, strip_markers=True,
    )
    response = JsonResponse({"html": result["html"]})
    response["Cache-Control"] = "no-store"
    return response
