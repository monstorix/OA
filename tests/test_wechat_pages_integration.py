"""公众号排版集成测试：扩展指引/下载与极简主题管理。"""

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
    _group("wx_guide", "公众号排版指引", {"docs.view", "docs.export", "api.manage", "templates.manage"})
    user = OAUser.objects.create(username="__wx_guide__")
    rbac.set_user_group(user.id, "wx_guide")
    client = _client(user)

    page = client.get(reverse("wechat_guide"))
    assert page.status_code == 200
    body = page.content.decode()
    assert "公众号排版" in body
    assert "微信主题" not in body
    assert "Firefox 扩展" in body
    assert "Chrome / Edge 扩展" in body
    assert reverse("wechat_extension_download", args=["firefox"]) in body
    assert reverse("wechat_extension_download", args=["chrome"]) in body
    assert reverse("api_token_new") in body
    assert reverse("wechat_styles") in body


def test_extension_download_is_packaged_and_patches_host_permissions(db):
    _group("wx_dl", "扩展下载", {"docs.view"})
    user = OAUser.objects.create(username="__wx_download__")
    rbac.set_user_group(user.id, "wx_dl")
    client = _client(user)

    for browser, suffix in (("firefox", ".xpi"), ("chrome", ".zip")):
        response = client.get(reverse("wechat_extension_download", args=[browser]))
        assert response.status_code == 200
        assert response["Content-Disposition"].startswith("attachment;")
        assert response["Cache-Control"] == "no-store"
        assert response["Content-Disposition"].endswith(suffix + '"')
        names, manifest = _manifest(response.content)
        for required in ("panel.html", "panel.js", "page-bridge.js", "wechat-content.js", "background.js"):
            assert required in names
        assert "http://localhost/*" in manifest["host_permissions"]
        content_scripts = manifest["content_scripts"]
        assert content_scripts[0]["js"] == ["page-bridge.js"] and content_scripts[0].get("world") == "MAIN"
        assert content_scripts[1]["js"] == ["wechat-content.js"]

    assert client.get(reverse("wechat_extension_download", args=["safari"])).status_code == 404
    assert Client(HTTP_HOST="localhost").get(
        reverse("wechat_extension_download", args=["firefox"])).status_code in (301, 302)


def test_docs_edit_entry_points_to_guide(db):
    _group("wx_entry", "编辑入口", {"docs.view", "docs.edit.own", "docs.export"})
    reporter = OAUser.objects.create(username="__wx_entry__")
    rbac.set_user_group(reporter.id, "wx_entry")
    doc = _doc(reporter, "入口稿")
    client = _client(reporter)

    response = client.get(reverse("docs_edit", args=[doc.id]))
    assert response.status_code == 200
    body = response.content.decode()
    assert reverse("wechat_guide") in body
    assert "公众号排版" in body
    assert "wechat_workbench" not in body


def test_theme_admin_crud_is_minimal_and_has_no_slots(db):
    _group("wx_theme_admin", "公众号主题管理", {
        "docs.view", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_theme_admin__")
    rbac.set_user_group(admin.id, "wx_theme_admin")
    client = _client(admin)

    listing = client.get(reverse("wechat_styles"))
    assert listing.status_code == 200
    assert "主题列表" in listing.content.decode()
    assert "新建主题" in listing.content.decode()
    assert "扩展安装指引" in listing.content.decode()

    new_page = client.get(reverse("wechat_styles") + "?edit=new")
    assert new_page.status_code == 200
    token_keys = {
        token["key"]
        for group in new_page.context["token_groups"] for token in group["tokens"]
    }
    assert token_keys == {"body_size", "line_height", "paragraph_gap",
                          "text_color", "accent_color", "title_align"}
    html = new_page.content.decode()
    assert 'name="token_body_size"' in html
    assert "wechatPresetTokenBases" in html
    assert 'name="slot_p"' not in html
    assert "高级样式" not in html

    saved = client.post(reverse("wechat_styles"), {
        "action": "save", "name": "极简主题", "base": "standard",
        "sortno": "1", "enabled": "1",
        "token_body_size": "18px", "token_text_color": "#123456",
        "token_title_align": "center",
    })
    assert saved.status_code == 302
    theme = WeChatStyle.objects.get(name="极简主题")
    assert theme.tokens == {
        "body_size": "18px", "text_color": "#123456", "title_align": "center",
    }

    edit_page = client.get(reverse("wechat_styles") + "?edit=%d" % theme.id)
    tokens = {
        token["key"]: token
        for group in edit_page.context["token_groups"] for token in group["tokens"]
    }
    assert tokens["body_size"]["value"] == "18px"
    assert tokens["text_color"]["swatch"] == "#123456"
    assert tokens["title_align"]["value"] == "center"

    response = client.post(reverse("wechat_styles"), {
        "action": "toggle", "style_id": str(theme.id),
    })
    assert response.status_code == 302
    theme.refresh_from_db()
    assert theme.enabled is False

    response = client.post(reverse("wechat_styles"), {
        "action": "delete", "style_id": str(theme.id),
    })
    assert response.status_code == 302
    assert not WeChatStyle.objects.filter(pk=theme.id).exists()

    _group("wx_theme_forbidden", "无主题权限", {"docs.view", "docs.export"})
    other = OAUser.objects.create(username="__wx_theme_no__")
    rbac.set_user_group(other.id, "wx_theme_forbidden")
    assert _client(other).get(reverse("wechat_styles")).status_code == 403


def test_copy_theme_creates_disabled_draft_with_same_tokens(db):
    _group("wx_theme_copy", "公众号主题复制", {
        "docs.view", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_theme_copy__")
    rbac.set_user_group(admin.id, "wx_theme_copy")
    theme = _theme("复制源主题", tokens={"text_color": "#123456"})
    client = _client(admin)

    response = client.get(reverse("wechat_styles") + "?copy=%d" % theme.id)
    assert response.status_code == 200
    assert response.context["editing"] is True
    assert response.context["form"]["id"] == ""
    assert response.context["form"]["enabled"] is False
    assert response.context["form"]["tokens"] == {"text_color": "#123456"}
    draft = client.post(reverse("wechat_styles"), {
        "action": "save", "name": "复制主题（副本）", "base": "standard",
        "sortno": "1", "enabled": "1", "token_text_color": "#123456",
    })
    assert draft.status_code == 302
    copied = WeChatStyle.objects.get(name="复制主题（副本）")
    assert copied.enabled is True
    assert copied.tokens == {"text_color": "#123456"}


def test_theme_preview_permission_and_real_doc_scope(db):
    from core.output import wechat

    _group("wx_preview_admin", "公众号主题预览", {
        "docs.view", "docs.edit.own", "docs.export", "templates.manage",
    })
    admin = OAUser.objects.create(username="__wx_preview__")
    rbac.set_user_group(admin.id, "wx_preview_admin")
    own = _doc(admin, "可预览稿件", "<p>真实稿件正文-ABC</p><script>alert(1)</script>")
    other_user = OAUser.objects.create(username="__wx_preview_other__")
    outsider = _doc(other_user, "无权预览稿件", "<p>秘密内容</p>")
    client = _client(admin)

    page = client.get(reverse("wechat_styles") + "?edit=new")
    assert page.status_code == 200
    assert own.id in {item["id"] for item in page.context["preview_docs"]}
    assert outsider.id not in {item["id"] for item in page.context["preview_docs"]}

    preview = client.post(reverse("wechat_style_preview"), {
        "base": "standard", "doc_id": str(own.id),
        "token_text_color": "#123456",
    })
    assert preview.status_code == 200
    assert "真实稿件正文-ABC" in preview.json()["html"]
    assert "color:#123456;" in preview.json()["html"]
    assert "<script>" not in preview.json()["html"]
    assert preview["Cache-Control"] == "no-store"

    hidden = client.post(reverse("wechat_style_preview"), {
        "base": "standard", "doc_id": str(outsider.id),
    })
    assert hidden.status_code == 404

    _group("wx_preview_noexport", "无导出权限预览", {
        "docs.view", "templates.manage",
    })
    no_export = OAUser.objects.create(username="__wx_prev_noexp__")
    rbac.set_user_group(no_export.id, "wx_preview_noexport")
    denied_client = _client(no_export)
    denied = denied_client.post(reverse("wechat_style_preview"), {
        "base": "standard", "doc_id": str(own.id),
    })
    assert denied.status_code == 403
    no_export_page = denied_client.get(reverse("wechat_styles") + "?edit=new")
    assert no_export_page.status_code == 200
    assert no_export_page.context["preview_docs"] == []

    denied_manage = client.post(reverse("wechat_style_preview"), {
        "base": "standard", "token_body_size": "18px",
    })
    assert denied_manage.status_code == 200
    assert "font-size:18px;" in denied_manage.json()["html"]
    assert len(wechat.TOKEN_ORDER) == 6
