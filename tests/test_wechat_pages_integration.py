"""内容编发集成测试：扩展指引/下载与极简主题管理。"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac
from core.auth import populate_session
from core.models import Doc, OAUser, Platform, Tag, WeChatStyle

pytestmark = pytest.mark.integration


def _client(user: OAUser) -> Client:
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=user.id))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _group(key: str, label: str, perms: set[str]) -> None:
    rbac.save_group(key, label, perms)


def _doc(reporter: OAUser, title: str, content: str = "<p>正文</p>") -> Doc:
    return Doc.objects.create(
        title=title, content=content, reporter=reporter,
        platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
    )


def _theme(name: str, base: str = "standard", tokens: dict | None = None, **kwargs) -> WeChatStyle:
    now = datetime.now()
    return WeChatStyle.objects.create(
        name=name, base=base, tokens=tokens or {},
        enabled=kwargs.pop("enabled", True), sortno=kwargs.pop("sortno", 0),
        created_at=now, updated_at=now, **kwargs,
    )


def _manifest(blob: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
    return names, manifest


def test_guide_renames_entry_and_shows_install_downloads(db):
    _group("wx_guide", "内容编发指引", {"docs.view", "docs.export", "api.manage", "templates.manage"})
    user = OAUser.objects.create(username="__wx_guide__")
    rbac.set_user_group(user.id, "wx_guide")
    client = _client(user)

    entry = client.get(reverse("publish_guide"))
    assert entry.status_code == 302
    assert entry["Location"] == reverse("publish_styles")
    page = client.get(reverse("publish_guide") + "?guide=1")
    assert page.status_code == 200
    body = page.content.decode()
    assert "内容编发" in body
    assert "公众号排版" not in body
    assert "<details" in body
    assert "微信主题" not in body
    assert "Firefox 扩展" in body
    assert "Chrome / Edge 扩展" in body
    firefox_url = reverse("publish_extension_download", args=["firefox"])
    chrome_url = reverse("publish_extension_download", args=["chrome"])
    assert firefox_url in body and chrome_url in body
    # 不能给下载链接加 download 属性：Firefox 排队时返回的是 HTML 等待页，
    # download 属性会把等待页当文件下载；真正的 XPI/ZIP 由响应头触发附件下载。
    assert ('href="%s" download' % firefox_url) not in body
    assert ('href="%s" download' % chrome_url) not in body
    assert reverse("account_tokens") in body
    assert reverse("api_token_new") in body
    assert reverse("publish_styles") in body
    # 最低浏览器版本来自扩展清单，不在模板里另写一份
    assert page.context["browser_min"]["firefox"] == "142.0"
    assert page.context["browser_min"]["chrome"] == "116"
    assert page.context["extension_version"]
    assert "Firefox %s 及以上" % page.context["browser_min"]["firefox"] in body


def test_guide_for_non_manager_has_no_theme_settings_redirect(db):
    _group("wx_guide_viewer", "内容编发查看", {"docs.view", "docs.export"})
    user = OAUser.objects.create(username="__wx_guide_viewer__")
    rbac.set_user_group(user.id, "wx_guide_viewer")
    client = _client(user)

    page = client.get(reverse("publish_guide"))
    assert page.status_code == 200
    body = page.content.decode()
    assert "Firefox 扩展" in body
    assert reverse("publish_extension_download", args=["firefox"]) in body
    assert reverse("account_tokens") in body


def test_legacy_wechat_paths_redirect_to_publish(db):
    client = Client(HTTP_HOST="localhost")
    for old, expected in (
        ("/wechat/", "/publish/"),
        ("/wechat/styles/?edit=new", "/publish/styles/?edit=new"),
        ("/wechat/extension/firefox/download/", "/publish/extension/firefox/download/"),
    ):
        response = client.get(old)
        assert response.status_code == 302
        assert response["Location"] == expected


def test_wechat_nav_follows_rundown():
    from core.context_processors import NAV_SECTIONS

    content = next(item for item in NAV_SECTIONS if item["key"] == "content")
    entry = next(item for item in content["items"] if item[0] == "publish_guide")
    assert entry[1] == "内容编发" and entry[2] == "bi-send"
    keys = [item[0] for item in content["items"]]
    assert keys.index("publish_guide") > keys.index("rd_list")
    assert keys.index("publish_guide") > keys.index("scores")


def test_extension_download_is_packaged_and_patches_host_permissions(db):
    _group("wx_dl", "扩展下载", {"docs.view", "docs.export"})
    user = OAUser.objects.create(username="__wx_download__")
    rbac.set_user_group(user.id, "wx_dl")
    client = _client(user)

    for browser, suffix in (("firefox", ".xpi"), ("chrome", ".zip")):
        response = client.get(reverse("publish_extension_download", args=[browser]))
        assert response.status_code == 200
        assert response["Content-Disposition"].startswith("attachment;")
        assert response["Cache-Control"] == "no-store"
        assert response["Content-Disposition"].endswith(suffix + '"')
        names, manifest = _manifest(response.content)
        for required in (
            "panel.html", "panel.js", "background.js",
            "adapters/wechat/content.js", "adapters/wechat/page-bridge.js",
            "icon-16.png", "icon-128.png",
        ):
            assert required in names
        assert manifest["name"] == "OA 编发助手"
        if browser == "firefox":
            assert manifest["browser_specific_settings"]["gecko"]["id"] == "oa-content-bridge@internal.local"
        assert "http://localhost/*" in manifest["host_permissions"]
        assert "https://mp.weixin.qq.com/*" in manifest["host_permissions"]
        assert "http://192.168.1.89/*" not in manifest["host_permissions"]
        assert manifest["optional_host_permissions"] == ["http://*/*", "https://*/*"]
        content_scripts = manifest["content_scripts"]
        assert content_scripts[0]["js"] == ["adapters/wechat/page-bridge.js"] and content_scripts[0].get("world") == "MAIN"
        assert content_scripts[1]["js"] == ["adapters/wechat/content.js"]

    assert client.get(reverse("publish_extension_download", args=["safari"])).status_code == 404
    assert Client(HTTP_HOST="localhost").get(
        reverse("publish_extension_download", args=["firefox"])).status_code in (301, 302)


def test_docs_edit_entry_points_to_guide(db):
    _group("wx_entry", "编辑入口", {"docs.view", "docs.edit.own", "docs.export"})
    reporter = OAUser.objects.create(username="__wx_entry__")
    rbac.set_user_group(reporter.id, "wx_entry")
    doc = _doc(reporter, "入口稿")
    client = _client(reporter)

    response = client.get(reverse("docs_edit", args=[doc.id]))
    assert response.status_code == 200
    body = response.content.decode()
    assert reverse("publish_guide") in body
    assert "内容编发" in body
    assert "公众号排版" not in body
    assert "wechat_workbench" not in body


def test_theme_admin_crud_is_minimal_and_has_no_slots(db):
    _group("wx_theme_admin", "编发主题管理", {
        "docs.view", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_theme_admin__")
    rbac.set_user_group(admin.id, "wx_theme_admin")
    client = _client(admin)

    listing = client.get(reverse("publish_styles"))
    assert listing.status_code == 200
    assert "主题列表" in listing.content.decode()
    assert "新建主题" in listing.content.decode()
    listing_body = listing.content.decode()
    assert "安装指引" in listing_body
    firefox_url = reverse("publish_extension_download", args=["firefox"])
    chrome_url = reverse("publish_extension_download", args=["chrome"])
    assert firefox_url in listing_body and chrome_url in listing_body
    assert ('href="%s" download' % firefox_url) not in listing_body
    assert ('href="%s" download' % chrome_url) not in listing_body
    assert "标准通讯" in listing_body and "GB/T 9704" in listing_body
    assert "基于此预置新建" in listing_body
    assert "?edit=new&amp;base=standard" in listing_body
    assert "?edit=new&amp;base=magazine" in listing_body
    assert "?edit=new&amp;base=brief" in listing_body

    new_page = client.get(reverse("publish_styles") + "?edit=new")
    assert new_page.status_code == 200
    token_keys = {
        token["key"]
        for group in new_page.context["token_groups"] for token in group["tokens"]
    }
    assert token_keys == {
        "font_family", "body_size", "line_height", "letter_spacing",
        "paragraph_indent", "paragraph_gap", "text_color", "body_align",
        "title_color", "title_align", "strong_weight", "accent_color", "subtle_bg",
    }
    html = new_page.content.decode()
    assert 'name="token_body_size"' in html
    assert "publishPresetTokenBases" in html
    assert "publishElementBase" in html
    assert "publishMarkerBase" in html
    assert "wechatPresetElementBases" not in html
    assert 'data-bs-validate' in html and 'novalidate' in html
    assert 'id="wsResetAll"' in html and 'id="wsTokenResetAll"' not in html
    assert 'name="slot_p"' not in html
    assert "高级样式" not in html
    assert 'name="marker_variant__导语"' in html
    assert 'name="element_h2_font_size"' in html
    assert 'name="element_p_line_height"' in html
    assert 'name="element_p_text_indent"' in html
    assert 'name="element_strong_font_weight"' in html
    assert 'name="token_paragraph_indent"' in html
    assert 'name="token_strong_weight"' in html
    assert 'id="wsSaveBar"' in html and 'form="styleForm"' in html
    assert 'id="wsResetTokens"' in html and 'id="wsResetElements"' in html and 'id="wsResetMarkers"' in html
    assert "GB/T 9704" in html and "中文排版需求" in html
    assert "wechatPresetElementBases" not in html

    saved = client.post(reverse("publish_styles"), {
        "action": "save", "name": "极简主题", "base": "standard",
        "sortno": "1", "enabled": "1",
        "token_body_size": "18px", "token_text_color": "#123456",
        "token_title_align": "center",
        "token_paragraph_indent": "0", "token_strong_weight": "800",
        "element_p_text_indent": "1em",
        "element_strong_font_weight": "600",
        "element_h4_font_size": "17px",
    })
    assert saved.status_code == 302
    theme = WeChatStyle.objects.get(name="极简主题")
    assert theme.tokens == {
        "body_size": "18px", "text_color": "#123456", "title_align": "center",
        "paragraph_indent": "0", "strong_weight": "800",
    }
    assert theme.elements == {
        "p": {"text_indent": "1em"},
        "strong": {"font_weight": "600"},
        "h4": {"font_size": "17px"},
    }

    edit_page = client.get(reverse("publish_styles") + "?edit=%d" % theme.id)
    tokens = {
        token["key"]: token
        for group in edit_page.context["token_groups"] for token in group["tokens"]
    }
    assert tokens["body_size"]["value"] == "18px"
    assert tokens["text_color"]["swatch"] == "#123456"
    assert tokens["title_align"]["value"] == "center"

    response = client.post(reverse("publish_styles"), {
        "action": "toggle", "style_id": str(theme.id),
    })
    assert response.status_code == 302
    theme.refresh_from_db()
    assert theme.enabled is False

    response = client.post(reverse("publish_styles"), {
        "action": "delete", "style_id": str(theme.id),
    })
    assert response.status_code == 302
    assert not WeChatStyle.objects.filter(pk=theme.id).exists()

    _group("wx_theme_forbidden", "无主题权限", {"docs.view", "docs.export"})
    other = OAUser.objects.create(username="__wx_theme_no__")
    rbac.set_user_group(other.id, "wx_theme_forbidden")
    assert _client(other).get(reverse("publish_styles")).status_code == 403


def test_theme_new_from_builtin_prefills_base_and_name(db):
    _group("wx_theme_from_preset", "按预置新建主题", {
        "docs.view", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_theme_preset__")
    rbac.set_user_group(admin.id, "wx_theme_from_preset")
    client = _client(admin)

    page = client.get(reverse("publish_styles") + "?edit=new&base=magazine")
    assert page.status_code == 200
    form = page.context["form"]
    assert form["base"] == "magazine"
    assert form["name"] == "深度专栏（自定义）"
    body = page.content.decode()
    assert "深度专栏" in body
    assert "正文 17px" in body
    assert "W3C《中文排版需求》" in body

    bad_base = client.get(reverse("publish_styles") + "?edit=new&base=unknown")
    assert bad_base.status_code == 200
    assert bad_base.context["form"]["base"] == "standard"


def test_theme_copy_and_layout_controls_contract(db):
    user = OAUser.objects.create(username="__wx_theme_layout__")
    _group("wx_theme_layout", "主题布局", {
        "docs.view", "docs.export", "templates.manage",
    })
    rbac.set_user_group(user.id, "wx_theme_layout")
    client = _client(user)

    page = client.get(reverse("publish_styles") + "?edit=new")
    body = page.content.decode()
    assert "app-save-bar" in body and 'id="wsSaveBar"' in body
    assert 'form="styleForm"' in body and "Ctrl+S" in body
    token_groups = {
        token["key"]: token
        for group in page.context["token_groups"] for token in group["tokens"]
    }
    assert token_groups["paragraph_indent"]["base_value"] == "缩进 2 字符"
    assert token_groups["strong_weight"]["base_value"] == "加粗"
    elements = {
        item["key"]: item
        for group in page.context["element_groups"] for item in group["elements"]
    }
    assert set(elements) == {
        "title", "h2", "h3", "h4", "p", "blockquote", "li", "signature", "strong", "em",
    }
    p_props = [prop["prop"] for prop in elements["p"]["props"]]
    assert "text_indent" in p_props
    strong_props = [prop["prop"] for prop in elements["strong"]["props"]]
    assert strong_props == ["color", "font_weight"]

    preview = client.post(reverse("publish_style_preview"), {
        "base": "standard", "token_paragraph_indent": "0",
        "token_strong_weight": "800",
        "element_p_text_indent": "1em",
        "element_strong_font_weight": "600",
        "element_h4_font_size": "17px",
    })
    assert preview.status_code == 200
    html = preview.json()["html"]
    assert "text-indent:1em;" in html
    assert "font-weight:600;" in html
    assert "font-size:17px;" in html

    bad = client.post(reverse("publish_styles"), {
        "action": "save", "name": "非法缩进主题", "base": "standard",
        "sortno": "1", "enabled": "1", "token_paragraph_indent": "3em",
    })
    assert bad.status_code == 200
    assert "首行缩进的值不在可选范围内" in bad.content.decode()


def test_copy_theme_creates_disabled_draft_with_same_tokens(db):
    _group("wx_theme_copy", "编发主题复制", {
        "docs.view", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_theme_copy__")
    rbac.set_user_group(admin.id, "wx_theme_copy")
    theme = _theme("复制源主题", tokens={"text_color": "#123456"})
    client = _client(admin)

    response = client.get(reverse("publish_styles") + "?copy=%d" % theme.id)
    assert response.status_code == 200
    assert response.context["editing"] is True
    assert response.context["form"]["id"] == ""
    assert response.context["form"]["enabled"] is False
    assert response.context["form"]["tokens"] == {"text_color": "#123456"}
    # 提示条统一走 _flash.html（图标 + 正文容器 + 关闭按钮）
    body = response.content.decode()
    assert "app-alert-icon" in body and "app-alert-body" in body
    draft = client.post(reverse("publish_styles"), {
        "action": "save", "name": "复制主题（副本）", "base": "standard",
        "sortno": "1", "enabled": "1", "token_text_color": "#123456",
    })
    assert draft.status_code == 302
    copied = WeChatStyle.objects.get(name="复制主题（副本）")
    assert copied.enabled is True
    assert copied.tokens == {"text_color": "#123456"}


def test_theme_preview_permission_and_real_doc_scope(db):
    from core.output import wechat

    _group("wx_preview_admin", "编发主题预览", {
        "docs.view", "docs.edit.own", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_preview__")
    rbac.set_user_group(admin.id, "wx_preview_admin")
    own = _doc(admin, "可预览稿件", "<p>真实稿件正文-ABC</p><script>alert(1)</script>")
    other_user = OAUser.objects.create(username="__wx_preview_other__")
    outsider = _doc(other_user, "无权预览稿件", "<p>秘密内容</p>")
    client = _client(admin)

    page = client.get(reverse("publish_styles") + "?edit=new")
    assert page.status_code == 200
    assert own.id in {item["id"] for item in page.context["preview_docs"]}
    assert outsider.id not in {item["id"] for item in page.context["preview_docs"]}

    preview = client.post(reverse("publish_style_preview"), {
        "base": "standard", "doc_id": str(own.id),
        "token_text_color": "#123456",
    })
    assert preview.status_code == 200
    assert "真实稿件正文-ABC" in preview.json()["html"]
    assert "color:#123456;" in preview.json()["html"]
    assert "<script>" not in preview.json()["html"]
    assert preview["Cache-Control"] == "no-store"

    hidden = client.post(reverse("publish_style_preview"), {
        "base": "standard", "doc_id": str(outsider.id),
    })
    assert hidden.status_code == 404

    _group("wx_preview_noexport", "无导出权限预览", {
        "docs.view", "templates.manage",
    })
    no_export = OAUser.objects.create(username="__wx_prev_noexp__")
    rbac.set_user_group(no_export.id, "wx_preview_noexport")
    denied_client = _client(no_export)
    denied = denied_client.post(reverse("publish_style_preview"), {
        "base": "standard", "doc_id": str(own.id),
    })
    assert denied.status_code == 403
    no_export_page = denied_client.get(reverse("publish_styles") + "?edit=new")
    assert no_export_page.status_code == 200
    assert no_export_page.context["preview_docs"] == []

    denied_manage = client.post(reverse("publish_style_preview"), {
        "base": "standard", "token_body_size": "18px",
    })
    assert denied_manage.status_code == 200
    assert "font-size:18px;" in denied_manage.json()["html"]
    assert len(wechat.TOKEN_ORDER) == 13


def test_theme_marker_styles_save_and_validate(db):
    now = datetime.now()
    style = WeChatStyle.objects.create(
        name="标记主题", base="standard", tokens={}, markers={},
        enabled=True, sortno=0, created_at=now, updated_at=now,
    )
    user = OAUser.objects.create(username="__wx_marker__")
    _group("wx_marker", "标记主题", {"docs.view", "docs.export", "templates.manage"})
    rbac.set_user_group(user.id, "wx_marker")
    client = _client(user)
    response = client.post(reverse("publish_styles"), {
        "action": "save", "style_id": str(style.id), "name": "标记主题",
        "base": "standard", "sortno": "1", "enabled": "1",
        "marker_variant__导语": "soft", "marker_background__导语": "#eef4fb",
        "marker_bold__导语": "1",
        "marker_variant__同期声": "bar", "marker_accent__同期声": "#ff0000",
    })
    assert response.status_code == 302
    style.refresh_from_db()
    assert style.markers["导语"] == {
        "variant": "soft", "bold": True, "background": "#eef4fb", "accent": "",
    }
    assert style.markers["同期声"]["variant"] == "bar"
    assert style.markers["同期声"]["accent"] == "#ff0000"

    bad = client.post(reverse("publish_styles"), {
        "action": "save", "style_id": str(style.id), "name": "标记主题",
        "base": "standard", "sortno": "1", "enabled": "1",
        "marker_variant__导语": "soft", "marker_background__导语": "red",
    })
    assert bad.status_code == 200
    assert "底色需为 #RRGGBB" in bad.content.decode()


def test_unicode_digits_do_not_500_theme_or_api(db):
    now = datetime.now()
    style = WeChatStyle.objects.create(
        name="数字主题", base="standard", tokens={}, markers={},
        enabled=True, sortno=0, created_at=now, updated_at=now,
    )
    user = OAUser.objects.create(username="__wx_digit__")
    _group("wx_digit", "数字", {"docs.view", "docs.export", "templates.manage", "api.manage"})
    rbac.set_user_group(user.id, "wx_digit")
    client = _client(user)
    response = client.post(reverse("publish_styles"), {
        "action": "save", "style_id": str(style.id), "name": "数字主题",
        "base": "standard", "sortno": "1", "enabled": "1",
        "tags": "²",
    })
    assert response.status_code == 200
    assert "所选标签无效" in response.context["message"]
    from core import wechat_themes
    assert wechat_themes.for_key("custom:²") is None


def test_guide_requires_wechat_permission(db):
    user = OAUser.objects.create(username="__wx_noperm__")
    _group("wx_noperm", "无排版权限", {"docs.view"})
    rbac.set_user_group(user.id, "wx_noperm")
    client = _client(user)
    assert client.get(reverse("publish_guide")).status_code == 403
    assert client.get(reverse("publish_extension_download", args=["firefox"])).status_code == 403


def test_theme_preview_applies_marker_keyword_styles(db):
    user = OAUser.objects.create(username="__wx_mkprev__")
    _group("wx_marker_preview", "预览", {"docs.view", "docs.export", "templates.manage"})
    rbac.set_user_group(user.id, "wx_marker_preview")
    client = _client(user)
    response = client.post(reverse("publish_style_preview"), {
        "base": "standard",
        "marker_variant__导语": "soft",
        "marker_background__导语": "#eef4fb",
        "marker_bold__导语": "1",
    })
    assert response.status_code == 200
    payload = response.json()
    html = payload["html"]
    assert "background-color:#eef4fb;" in html
    assert "【导语】" not in html
    # 继承值随预览回传，前端不再自行推算级联
    assert "element_base" in payload and "marker_base" in payload
    assert "p" in payload["element_base"]


def test_preset_rows_are_db_backed_editable_and_undeletable(db):
    from core import wechat_themes
    from core.output import wechat

    rows = {s.slug: s for s in WeChatStyle.objects.filter(slug__isnull=False)}
    assert set(rows) == {"standard", "magazine", "brief"}
    standard = rows["standard"]
    assert standard.styles["p"].startswith("margin:")
    assert standard.components["quote"] == "bar"

    user = OAUser.objects.create(username="__wx_preset_row__")
    _group("wx_preset_row", "预置方案编辑", {
        "docs.view", "docs.export", "templates.manage",
    })
    rbac.set_user_group(user.id, "wx_preset_row")
    client = _client(user)

    listing = client.get(reverse("publish_styles"))
    body = listing.content.decode()
    assert "预置方案" in body and "恢复默认" in body
    blocked = client.post(reverse("publish_styles"), {
        "action": "delete", "style_id": str(standard.id),
    })
    assert blocked.status_code == 302
    assert "msg=preset_locked" in blocked["Location"]
    assert WeChatStyle.objects.filter(pk=standard.id).exists()

    edit = client.get(reverse("publish_styles") + "?edit=%d" % standard.id)
    assert edit.status_code == 200
    assert edit.context["form"]["is_preset"] is True
    assert "component_heading" in edit.content.decode()

    original_p = standard.styles["p"]
    saved = client.post(reverse("publish_styles"), {
        "action": "save", "style_id": str(standard.id), "name": standard.name,
        "base": "standard", "sortno": "0", "enabled": "1",
        "token_text_color": "#123456", "element_h2_color": "#aa0000",
        "component_heading": "number", "component_lead": "bar",
        "component_table_variant": "plain", "component_table_wrap": "1",
        "component_quote": "card",
    })
    assert saved.status_code == 302
    standard.refresh_from_db()
    assert standard.tokens["text_color"] == "#123456"
    assert standard.elements["h2"]["color"] == "#aa0000"
    assert standard.components["heading"] == "number"
    assert standard.components["lead"] == "bar"
    assert standard.components["table"] == {"variant": "plain", "wrap": 1}
    # 预置基础槽位规则保存在数据库且不被表单覆盖。
    assert standard.styles["p"] == original_p

    resolved = wechat_themes.for_key("standard")
    assert resolved["tokens"]["text_color"] == "#123456"
    assert resolved["components"]["heading"] == "number"
    rendered = wechat.render_preview(
        "标题", "<h2>小节</h2><p>正文</p>", resolved["base"],
        tokens=resolved["tokens"], elements=resolved["elements"],
        markers=resolved["markers"], base_styles=resolved["base_styles"],
        components=resolved["components"],
    )["html"]
    assert ">01</span>" in rendered and "color:#123456;" in rendered

    # 自定义主题继承所基于预置方案当前配置，再叠加自身覆盖。
    custom = _theme(
        "继承预置主题", base="standard",
        tokens={"body_size": "18px"}, components={},
    )
    inherited = wechat_themes.style_def(custom)
    assert inherited["tokens"]["text_color"] == "#123456"
    assert inherited["tokens"]["body_size"] == "18px"
    assert inherited["elements"]["h2"]["color"] == "#aa0000"
    assert inherited["components"]["heading"] == "number"
    assert inherited["components"]["table"] == {"variant": "plain", "wrap": 1}

    reset = client.post(reverse("publish_styles"), {
        "action": "reset_preset", "style_id": str(standard.id),
    })
    assert reset.status_code == 302 and "msg=reset" in reset["Location"]
    standard.refresh_from_db()
    assert standard.tokens == {} and standard.elements == {} and standard.markers == {}
    assert standard.components == wechat.default_components()
    assert standard.styles["p"] == wechat.PRESETS["standard"]["p"]
    after = wechat.render_preview(
        "标题", "<p>正文</p>", "standard",
        tokens=wechat_themes.for_key("standard")["tokens"],
        base_styles=wechat_themes.for_key("standard")["base_styles"],
    )["html"]
    assert "#123456" not in after


def test_theme_elements_and_custom_marker_save_and_preview(db):
    user = OAUser.objects.create(username="__wx_elements__")
    _group("wx_elements", "元素样式", {
        "docs.view", "docs.export", "templates.manage",
    })
    rbac.set_user_group(user.id, "wx_elements")
    client = _client(user)
    data = {
        "action": "save", "name": "元素主题", "base": "standard",
        "sortno": "1", "enabled": "1",
        "token_body_size": "18px", "token_text_color": "#123456",
        "element_h2_font_size": "24px", "element_h2_color": "#ff0000",
        "element_p_line_height": "2.1",
        "marker_variant__关注": "soft",
        "marker_background__关注": "#eef4fb",
        "marker_font_size__关注": "17px",
        "marker_text_color__关注": "#0055aa",
        "marker_bold__关注": "1",
    }
    response = client.post(reverse("publish_styles"), data)
    assert response.status_code == 302
    style = WeChatStyle.objects.get(name="元素主题")
    assert style.elements == {
        "h2": {"font_size": "24px", "color": "#ff0000"},
        "p": {"line_height": "2.1"},
    }
    assert style.markers["关注"] == {
        "variant": "soft", "background": "#eef4fb", "accent": "",
        "bold": True, "font_size": "17px", "text_color": "#0055aa",
    }

    edit = client.get(reverse("publish_styles") + "?edit=%d" % style.id)
    assert edit.status_code == 200
    items = {
        item["key"]: item
        for group in edit.context["element_groups"] for item in group["elements"]
    }
    assert items["h2"]["has_override"] is True
    h2props = {prop["prop"]: prop for prop in items["h2"]["props"]}
    assert h2props["font_size"]["value"] == "24px"
    assert h2props["color"]["value"] == "#ff0000"
    rows = {row["keyword"]: row for row in edit.context["marker_rows"]}
    assert rows["关注"]["removable"] is True
    assert rows["关注"]["font_size"] == "17px"
    assert rows["关注"]["text_color"] == "#0055aa"
    assert rows["导语"]["removable"] is False

    preview = client.post(reverse("publish_style_preview"), data)
    assert preview.status_code == 200
    html = preview.json()["html"]
    assert "这是关键词「关注」的标记块预览。" in html
    assert "background-color:#eef4fb;" in html
    assert "font-size:17px;" in html
    assert "color:#0055aa;" in html
    assert "font-size:24px;" in html
    assert "color:#ff0000;" in html

    bad = client.post(reverse("publish_styles"), {
        "action": "save", "name": "坏标签主题", "base": "standard",
        "sortno": "1", "enabled": "1",
        "marker_variant__bad keyword": "soft",
    })
    assert bad.status_code == 200
    assert "标记关键词格式不正确" in bad.content.decode()
