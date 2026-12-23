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
from core.output import wechat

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
    assert entry.status_code == 200, "内容编发入口应直接展示扩展安装与连接指引，不再自动跳主题页"
    page = client.get(reverse("publish_guide") + "?guide=1")
    assert page.status_code == 200
    body = page.content.decode()
    assert "内容编发" in entry.content.decode()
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
    assert reverse("publish_styles") not in body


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
    # 编发主题作为可复用资源归入内容资源，不再挂在内容编发入口下
    assert "publish_styles" not in entry[3]
    resources = next(item for item in NAV_SECTIONS if item["key"] == "resources")
    theme = next(item for item in resources["items"] if item[0] == "publish_styles")
    assert theme[1] == "编发主题" and theme[2] == "bi-palette"
    assert "publish_style_designer" in theme[3] and theme[4] == "templates.manage"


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


def test_theme_list_actions_and_designer_entry(db):
    _group("wx_theme_admin", "主题管理员", {
        "docs.view", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_theme_admin__")
    rbac.set_user_group(admin.id, "wx_theme_admin")
    client = _client(admin)

    listing = client.get(reverse("publish_styles"))
    assert listing.status_code == 200
    listing_body = listing.content.decode()
    assert "主题列表" in listing_body and "新建主题" in listing_body
    assert "安装指引" in listing_body
    firefox_url = reverse("publish_extension_download", args=["firefox"])
    chrome_url = reverse("publish_extension_download", args=["chrome"])
    assert firefox_url in listing_body and chrome_url in listing_body
    assert ('href="%s" download' % firefox_url) not in listing_body
    assert ('href="%s" download' % chrome_url) not in listing_body
    assert "标准通讯" in listing_body
    assert "预置方案" in listing_body and "恢复默认" in listing_body
    # 内置预置已在主题列表中直接展示，不再重复冗长介绍块
    assert "内置预置" not in listing_body
    assert "基于此预置新建" not in listing_body
    designer_url = reverse("publish_style_designer")
    assert (designer_url + "?base=standard") in listing_body
    # 旧表单与旧预览脚本已拆除
    assert "styleForm" not in listing_body and "publish_styles.js" not in listing_body

    theme = _theme("列表操作主题", tokens={"text_color": "#123456"})
    listing = client.get(reverse("publish_styles"))
    listing_body = listing.content.decode()
    assert (designer_url + "?style_id=%d" % theme.id) in listing_body
    assert (designer_url + "?copy=%d" % theme.id) in listing_body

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


def test_designer_copy_custom_draft_keeps_tokens(db):
    _group("wx_theme_copy", "编发主题复制", {
        "docs.view", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_theme_copy__")
    rbac.set_user_group(admin.id, "wx_theme_copy")
    theme = _theme("复制源主题", tokens={"text_color": "#123456"})
    client = _client(admin)

    response = client.get(reverse("publish_designer_bootstrap") + "?copy=%d" % theme.id)
    assert response.status_code == 200
    copied = response.json()["theme"]
    assert copied["id"] == 0 and copied["enabled"] is False
    assert copied["tokens"] == {"text_color": "#123456"}
    assert copied["name"].endswith("副本")

    saved = client.post(reverse("publish_designer_save"), data=json.dumps({
        "name": "复制主题（副本）", "base": "standard", "sortno": 1, "enabled": True,
        "tokens": {"text_color": "#123456"}, "elements": {}, "markers": {},
        "components": {},
    }), content_type="application/json")
    assert saved.status_code == 200
    created = WeChatStyle.objects.get(pk=saved.json()["theme"]["id"])
    assert created.enabled is True and created.tokens == {"text_color": "#123456"}


def test_designer_preview_permission_and_real_doc_scope(db):
    _group("wx_preview_admin", "编发主题预览", {
        "docs.view", "docs.edit.own", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_preview__")
    rbac.set_user_group(admin.id, "wx_preview_admin")
    own = _doc(admin, "可预览稿件", "<p>真实稿件正文-ABC</p><script>alert(1)</script>")
    other_user = OAUser.objects.create(username="__wx_preview_other__")
    outsider = _doc(other_user, "无权预览稿件", "<p>秘密内容</p>")
    client = _client(admin)

    boot = client.get(reverse("publish_designer_bootstrap") + "?base=standard")
    assert boot.status_code == 200
    doc_ids = {item["id"] for item in boot.json()["preview_docs"]}
    assert own.id in doc_ids and outsider.id not in doc_ids

    preview = client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard", "doc_id": own.id,
        "tokens": {"text_color": "#123456"},
    }), content_type="application/json")
    assert preview.status_code == 200
    html = preview.json()["html"]
    assert "真实稿件正文-ABC" in html and "color:#123456;" in html
    assert "<script>" not in html
    assert preview["Cache-Control"] == "no-store"

    hidden = client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard", "doc_id": outsider.id,
    }), content_type="application/json")
    assert hidden.status_code == 404

    _group("wx_preview_noexport", "无导出权限预览", {
        "docs.view", "templates.manage",
    })
    no_export = OAUser.objects.create(username="__wx_prev_noexp__")
    rbac.set_user_group(no_export.id, "wx_preview_noexport")
    denied_client = _client(no_export)
    denied = denied_client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard", "doc_id": own.id,
    }), content_type="application/json")
    assert denied.status_code == 403
    no_export_boot = denied_client.get(reverse("publish_designer_bootstrap") + "?base=standard")
    assert no_export_boot.status_code == 200
    assert no_export_boot.json()["preview_docs"] == []


def test_designer_marker_and_element_validation(db):
    user = OAUser.objects.create(username="__wx_marker__")
    _group("wx_marker", "标记主题", {"docs.view", "docs.export", "templates.manage"})
    rbac.set_user_group(user.id, "wx_marker")
    client = _client(user)

    preview = client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard",
        "markers": {
            "导语": {"variant": "soft", "background": "#eef4fb", "bold": True},
            "同期声": {"variant": "bar", "accent": "#ff0000"},
        },
        "tokens": {"paragraph_indent": "0", "strong_weight": "800"},
        "elements": {
            "p": {"text_indent": "1em"},
            "strong": {"font_weight": "600"},
            "h4": {"font_size": "17px"},
        },
    }), content_type="application/json")
    assert preview.status_code == 200
    payload = preview.json()
    html = payload["html"]
    assert "background-color:#eef4fb;" in html
    assert "【导语】" not in html
    assert "text-indent:1em;" in html and "font-weight:600;" in html
    assert "font-size:17px;" in html
    # 继承值随预览回传，前端不再自行推算级联
    assert "element_base" in payload and "marker_base" in payload
    assert "p" in payload["element_base"]
    assert payload["marker_base"]["background"]

    saved = client.post(reverse("publish_designer_save"), data=json.dumps({
        "name": "标记主题", "base": "standard", "sortno": 1, "enabled": True,
        "markers": {
            "导语": {"variant": "soft", "background": "#eef4fb", "bold": True},
            "同期声": {"variant": "bar", "accent": "#ff0000"},
            "关注": {
                "variant": "soft", "background": "#eef4fb",
                "font_size": "17px", "text_color": "#0055aa", "bold": True,
            },
        },
        "tokens": {}, "elements": {}, "components": {},
    }), content_type="application/json")
    assert saved.status_code == 200
    style = WeChatStyle.objects.get(pk=saved.json()["theme"]["id"])
    assert style.markers["导语"] == {
        "variant": "soft", "bold": True, "background": "#eef4fb", "accent": "",
    }
    assert style.markers["同期声"]["variant"] == "bar"
    assert style.markers["同期声"]["accent"] == "#ff0000"
    assert style.markers["关注"]["text_color"] == "#0055aa"

    bad_color = client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard",
        "markers": {"导语": {"variant": "soft", "background": "red"}},
    }), content_type="application/json")
    assert bad_color.status_code == 400
    assert "底色需为 #RRGGBB" in bad_color.json()["error"]

    bad_keyword = client.post(reverse("publish_designer_save"), data=json.dumps({
        "name": "坏标签主题", "base": "standard", "sortno": 1, "enabled": True,
        "markers": {"bad keyword": {"variant": "soft"}},
        "tokens": {}, "elements": {}, "components": {},
    }), content_type="application/json")
    assert bad_keyword.status_code == 400
    assert "标记关键词格式不正确" in bad_keyword.json()["error"]

    bad_indent = client.post(reverse("publish_designer_save"), data=json.dumps({
        "name": "非法缩进主题", "base": "standard", "sortno": 1, "enabled": True,
        "tokens": {"paragraph_indent": "3em"}, "elements": {}, "markers": {},
        "components": {},
    }), content_type="application/json")
    assert bad_indent.status_code == 400
    assert "首行缩进的值不在可选范围内" in bad_indent.json()["error"]


def test_unicode_digits_do_not_500_theme_or_api(db):
    user = OAUser.objects.create(username="__wx_digit__")
    _group("wx_digit", "数字", {"docs.view", "docs.export", "templates.manage", "api.manage"})
    rbac.set_user_group(user.id, "wx_digit")
    client = _client(user)
    response = client.post(reverse("publish_designer_save"), data=json.dumps({
        "name": "数字主题", "base": "standard", "sortno": 1, "enabled": True,
        "tags": ["²"], "tokens": {}, "elements": {}, "markers": {}, "components": {},
    }), content_type="application/json")
    assert response.status_code == 400
    assert "标签" in response.json()["error"]
    from core import wechat_themes
    assert wechat_themes.for_key("custom:²") is None


def test_guide_requires_wechat_permission(db):
    user = OAUser.objects.create(username="__wx_noperm__")
    _group("wx_noperm", "无排版权限", {"docs.view"})
    rbac.set_user_group(user.id, "wx_noperm")
    client = _client(user)
    assert client.get(reverse("publish_guide")).status_code == 403
    assert client.get(reverse("publish_extension_download", args=["firefox"])).status_code == 403


def test_preset_rows_are_db_backed_editable_and_undeletable(db):
    user = OAUser.objects.create(username="__wx_preset_row__")
    _group("wx_preset_row", "预置方案", {
        "docs.view", "docs.export", "templates.manage",
    })
    rbac.set_user_group(user.id, "wx_preset_row")
    client = _client(user)
    standard = WeChatStyle.objects.get(slug="standard")

    listing = client.get(reverse("publish_styles"))
    body = listing.content.decode()
    assert "预置方案" in body and "恢复默认" in body
    blocked = client.post(reverse("publish_styles"), {
        "action": "delete", "style_id": str(standard.id),
    })
    assert blocked.status_code == 302
    assert "msg=preset_locked" in blocked["Location"]
    assert WeChatStyle.objects.filter(pk=standard.id).exists()

    saved = client.post(reverse("publish_designer_save"), data=json.dumps({
        "style_id": standard.id, "name": standard.name, "base": "standard",
        "sortno": 0, "enabled": True,
        "tokens": {"text_color": "#123456"},
        "elements": {"h2": {"color": "#AA0000"}},
        "markers": {},
        "components": {
            "heading": "number", "lead": "bar",
            "table": {"variant": "plain", "wrap": 1}, "quote": "card",
        },
    }), content_type="application/json")
    assert saved.status_code == 200
    standard.refresh_from_db()
    assert standard.tokens == {"text_color": "#123456"}
    assert standard.components["heading"] == "number"
    assert standard.components["table"] == {"variant": "plain", "wrap": 1}
    assert standard.base == "standard"

    boot = client.get(reverse("publish_designer_bootstrap") + "?style_id=%d" % standard.id)
    theme_data = boot.json()["theme"]
    assert theme_data["is_preset"] is True and theme_data["slug"] == "standard"
    assert theme_data["tokens"] == {"text_color": "#123456"}
    assert theme_data["components"]["table"] == {"variant": "plain", "wrap": 1}



def test_designer_page_bootstrap_copy_and_reset(db):
    user = OAUser.objects.create(username="__wx_designer_page__")
    _group("wx_designer_page", "设计器页面", {
        "docs.view", "docs.export", "templates.manage",
    })
    rbac.set_user_group(user.id, "wx_designer_page")
    client = _client(user)
    standard = WeChatStyle.objects.get(slug="standard")

    page = client.get(reverse("publish_style_designer") + "?base=magazine")
    assert page.status_code == 200
    body = page.content.decode()
    assert 'id="designerApp"' in body
    assert 'id="dsCanvasFrame"' in body and 'id="dsInspectorBody"' in body
    assert 'id="dsLayerList"' in body and 'id="dsSampleSelect"' in body
    assert 'id="dsAssetList"' in body
    assert "publish_designer.js" in body and "publish_designer.css" in body
    assert reverse("publish_designer_bootstrap") in body
    assert reverse("publish_designer_preview") in body
    assert reverse("publish_designer_save") in body
    assert "styleForm" not in body

    missing = client.get(reverse("publish_style_designer") + "?style_id=999999")
    assert missing.status_code == 404

    copy = client.get(reverse("publish_designer_bootstrap") + "?copy=%d" % standard.id)
    assert copy.status_code == 200
    copied = copy.json()["theme"]
    assert copied["id"] == 0 and copied["slug"] == ""
    assert copied["base"] == "standard" and copied["is_preset"] is False
    assert copied["name"].endswith("副本") and copied["styles"] == {}
    assert copied["components"]["heading"] == "plain"

    standard.tokens = {"text_color": "#123456"}
    standard.elements = {"h2": {"color": "#AA0000"}}
    standard.markers = {"关注": {"variant": "soft", "bold": True}}
    standard.components = {"heading": "number", "table": {"variant": "plain", "wrap": 1}}
    standard.decorations = {"title": {"asset": "tag", "label": "专题"}}
    standard.save()
    reset = client.post(reverse("publish_designer_reset_preset"), data=json.dumps({
        "style_id": standard.id,
    }), content_type="application/json")
    assert reset.status_code == 200
    reset_theme = reset.json()["theme"]
    standard.refresh_from_db()
    assert standard.tokens == {} and standard.elements == {} and standard.markers == {}
    assert standard.components["heading"] == "plain"
    assert standard.decorations == {}
    assert standard.styles["p"] == wechat.PRESETS["standard"]["p"]
    assert reset_theme["tokens"] == {} and reset_theme["components"]["heading"] == "plain"

    now = datetime.now()
    custom = WeChatStyle.objects.create(
        name="不可重置", base="standard", tokens={},
        components=wechat.default_components(), created_at=now, updated_at=now,
    )
    denied = client.post(reverse("publish_designer_reset_preset"), data=json.dumps({
        "style_id": custom.id,
    }), content_type="application/json")
    assert denied.status_code == 400 and denied.json()["ok"] is False


def test_designer_decorations_roundtrip(db):
    user = OAUser.objects.create(username="__wx_deco__")
    _group("wx_deco", "装饰主题", {"docs.view", "docs.export", "templates.manage"})
    rbac.set_user_group(user.id, "wx_deco")
    client = _client(user)

    boot = client.get(reverse("publish_designer_bootstrap") + "?base=standard")
    assert boot.status_code == 200
    schema = boot.json()["schema"]
    assert schema["decorations_order"] == ["title", "divider", "signature"]
    assert schema["block_decorations_order"] == [
        "body", "lead", "sync", "scene", "blockquote", "li",
        "h2", "h3", "h4",
    ]
    assert "left-bar" in [
        item["value"] for item in schema["block_decorations"]["body"]["assets"]
    ]
    assert schema["marker_decorations"]["default_label"] == "标记"
    assert "label" in [
        item["value"] for item in schema["marker_decorations"]["assets"]
    ]
    title_assets = [item["value"] for item in schema["decorations"]["title"]["assets"]]
    assert "rule_tag" in title_assets and "stamp" in [
        item["value"] for item in schema["decorations"]["signature"]["assets"]
    ]

    deco = {
        "title": {"asset": "tag", "label": "独家", "color": "#AA0000"},
        "divider": {"asset": "diamond", "label": "", "color": ""},
        "signature": {"asset": "stamp", "label": "完", "color": ""},
        "blocks": {
            "body": {"asset": "left-bar", "label": "", "color": "#1155AA", "background": ""},
            "lead": {"asset": "label", "label": "导语", "color": "", "background": ""},
            "sync": {"asset": "none", "label": "", "color": "", "background": ""},
            "scene": {"asset": "none", "label": "", "color": "", "background": ""},
            "blockquote": {"asset": "card", "label": "", "color": "", "background": "#F0F4FA"},
            "li": {"asset": "none", "label": "", "color": "", "background": ""},
            "h2": {"asset": "none", "label": "", "color": "", "background": ""},
            "h3": {"asset": "none", "label": "", "color": "", "background": ""},
            "h4": {"asset": "none", "label": "", "color": "", "background": ""},
        },
        "markers": {
            "导语": {"asset": "label", "label": "重点", "color": "", "background": ""},
        },
    }
    preview = client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard", "decorations": deco,
        "markers": {"导语": {"variant": "soft", "background": "#eef4fb"}},
        "editor_targets": True,
    }), content_type="application/json")
    assert preview.status_code == 200
    data = preview.json()
    assert 'data-ws-target="hr">◆</p>' in data["html"]
    assert ">独家</span>" in data["html"]
    assert ">完</span>" in data["html"]
    assert "border-left:4px solid #1155AA;" in data["html"]
    assert ">重点</span>" in data["html"]
    assert data["decorations"]["title"]["asset"] == "tag"
    assert data["decorations"]["blocks"]["body"]["asset"] == "left-bar"

    bad = client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard",
        "decorations": {"title": {"asset": "tag", "color": "red"}},
    }), content_type="application/json")
    assert bad.status_code == 400
    assert "装饰颜色需为 #RRGGBB" in bad.json()["error"]

    saved = client.post(reverse("publish_designer_save"), data=json.dumps({
        "name": "装饰主题", "base": "standard", "sortno": 2, "enabled": True,
        "tokens": {}, "elements": {},
        "markers": {"导语": {"variant": "soft", "background": "#eef4fb"}},
        "components": {}, "decorations": deco,
    }), content_type="application/json")
    assert saved.status_code == 200
    style_id = saved.json()["theme"]["id"]
    style = WeChatStyle.objects.get(pk=style_id)
    assert style.decorations["title"]["label"] == "独家"
    assert style.decorations["markers"]["导语"]["label"] == "重点"
    assert saved.json()["theme"]["decorations"]["divider"]["asset"] == "diamond"

    loaded = client.get(
        reverse("publish_designer_bootstrap") + "?style_id=%d" % style_id
    ).json()
    loaded_deco = loaded["theme"]["decorations"]
    assert loaded_deco["title"] == deco["title"]
    assert loaded_deco["blocks"] == deco["blocks"]
    assert loaded_deco["markers"] == deco["markers"]

    copied = client.get(
        reverse("publish_designer_bootstrap") + "?copy=%d" % style_id
    ).json()
    assert copied["theme"]["decorations"]["title"]["label"] == "独家"

    from core import wechat_themes
    resolved = wechat_themes.for_key("custom:%d" % style_id)
    assert resolved["decorations"]["divider"]["asset"] == "diamond"


def test_designer_bootstrap_preview_and_save(db):
    user = OAUser.objects.create(username="__wx_designer__")
    _group("wx_designer", "主题设计器", {
        "docs.view", "docs.export", "templates.manage",
    })
    rbac.set_user_group(user.id, "wx_designer")
    client = _client(user)
    standard = WeChatStyle.objects.get(slug="standard")

    boot = client.get(reverse("publish_designer_bootstrap") + "?style_id=%d" % standard.id)
    assert boot.status_code == 200
    data = boot.json()
    assert data["ok"] is True
    assert data["theme"]["slug"] == "standard"
    assert data["theme"]["components"]["heading"] == "plain"
    assert data["meta"]["preset"]["slug"] == "standard"
    assert {"tokens", "elements", "components", "markers"} <= set(data["schema"])
    assert data["sample"]["title"] and data["sample"]["content"]
    assert any(item["slug"] == "standard" for item in data["presets"])

    blank = client.get(reverse("publish_designer_bootstrap") + "?base=magazine").json()
    assert blank["theme"]["id"] == 0 and blank["theme"]["base"] == "magazine"

    preview = client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard",
        "tokens": {"text_color": "#135724"},
        "elements": {"h2": {"color": "#AA0000"}},
        "markers": {
            "关注": {
                "variant": "card", "background": "#eef4fb", "accent": "#1d5caf", "bold": True,
            },
        },
        "components": {"heading": "number", "table": {"variant": "bordered", "wrap": 1}},
        "editor_targets": True,
    }), content_type="application/json")
    assert preview.status_code == 200
    preview_data = preview.json()
    assert preview_data["ok"] is True and preview_data["editor_targets"] is True
    preview_html = preview_data["html"]
    for target in (
        "title", "container", "body", "lead", "sync", "h2", "blockquote",
        "table", "img", "signature", "marker:关注",
    ):
        assert 'data-ws-target="%s"' % target in preview_html
    assert ">01</span>" in preview_html
    assert "color:#135724;" in preview_html
    assert preview_data["slots"]["p"]

    plain_preview = client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard", "editor_targets": False,
    }), content_type="application/json")
    assert plain_preview.status_code == 200
    assert "data-ws-target" not in plain_preview.json()["html"]

    bad = client.post(reverse("publish_designer_preview"), data=json.dumps({
        "base": "standard", "tokens": {"text_color": "red"},
    }), content_type="application/json")
    assert bad.status_code == 400 and bad.json()["ok"] is False

    saved = client.post(reverse("publish_designer_save"), data=json.dumps({
        "name": "设计器主题", "base": "standard", "sortno": 3, "enabled": False,
        "description": "说明", "basis": "依据", "summary": "摘要",
        "tokens": {"text_color": "#135724"},
        "elements": {"h2": {"color": "#AA0000"}},
        "markers": {"关注": {"variant": "card", "bold": True}},
        "components": {
            "heading": "number",
            "table": {"variant": "plain", "wrap": 1},
        },
        "platforms": [], "tags": [],
    }), content_type="application/json")
    assert saved.status_code == 200
    saved_theme = saved.json()["theme"]
    style = WeChatStyle.objects.get(pk=saved_theme["id"])
    assert style.name == "设计器主题" and style.enabled is False
    assert style.tokens["text_color"] == "#135724"
    assert style.components["heading"] == "number"
    assert style.components["table"] == {"variant": "plain", "wrap": 1}
    assert style.slug is None and style.styles == {}

    original_styles = dict(standard.styles)
    updated = client.post(reverse("publish_designer_save"), data=json.dumps({
        "style_id": standard.id, "name": standard.name, "base": "magazine",
        "sortno": standard.sortno, "enabled": True,
        "tokens": {"text_color": "#222222"}, "elements": {}, "markers": {},
        "components": {"heading": "number", "table": {"variant": "bordered", "wrap": 0}},
    }), content_type="application/json")
    assert updated.status_code == 200
    standard.refresh_from_db()
    # 预置方案基础类型与数据库槽位规则保持锁定，不允许通过设计器改写。
    assert standard.base == "standard" and standard.styles == original_styles

    duplicate = client.post(reverse("publish_designer_save"), data=json.dumps({
        "name": "设计器主题", "base": "standard", "tokens": {},
        "elements": {}, "markers": {}, "components": {},
    }), content_type="application/json")
    assert duplicate.status_code == 400
    assert duplicate.json()["ok"] is False
    assert duplicate.json()["errors"][0]["field"] == "name"
