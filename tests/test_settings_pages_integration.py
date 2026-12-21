"""个人页与站点设置改版集成用例：分组导航、表单动作与刷新后保持当前分类。"""

from __future__ import annotations

import re

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac, siteconfig, themes
from core.auth import hash_password, populate_session, verify_password
from core.models import OAUser

pytestmark = pytest.mark.integration


def _session_client(uid: int, group: str = "") -> Client:
    if group:
        rbac.set_user_group(uid, group)
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _active_pane(html: str) -> str:
    match = re.search(r'tab-pane active[^>]*id="([^"]+)"', html)
    return match.group(1) if match else ""


def test_personal_settings_architecture_tabs_and_password_action(db):
    user = OAUser.objects.create(
        username="settings_user",
        password=hash_password("old-pass-123"),
    )
    client = _session_client(user.id)
    page = client.get(reverse("myinfo"))
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "app-settings-nav" in html and "app-profile-avatar" in html
    assert _active_pane(html) == "profilePane-account"
    assert "个人访问令牌" in html and "已授权应用" in html
    assert reverse("account_tokens") in html
    assert reverse("account_authorizations") in html
    # tab 参数可直接定位到指定分类
    security = client.get(reverse("myinfo") + "?tab=security").content.decode("utf-8")
    assert _active_pane(security) == "profilePane-security"

    # 错误当前密码：留在安全面板并提示
    wrong = client.post(reverse("myinfo"), {
        "action": "password", "old_pass": "wrong",
        "new_pass": "new-pass-456", "new_pass2": "new-pass-456",
    })
    assert wrong.status_code == 200
    wrong_html = wrong.content.decode("utf-8")
    assert "当前登录密码不正确" in wrong_html
    assert _active_pane(wrong_html) == "profilePane-security"
    user.refresh_from_db()
    assert verify_password("old-pass-123", user.password)

    # 正确改密：当前会话保持登录，其他设备会话因 session_version 递增而失效
    old_version = user.session_version
    changed = client.post(reverse("myinfo"), {
        "action": "password", "old_pass": "old-pass-123",
        "new_pass": "new-pass-456", "new_pass2": "new-pass-456",
    })
    assert changed.status_code == 200
    changed_html = changed.content.decode("utf-8")
    assert "密码已更新" in changed_html
    assert _active_pane(changed_html) == "profilePane-security"
    user.refresh_from_db()
    assert verify_password("new-pass-456", user.password)
    assert not verify_password("old-pass-123", user.password)
    assert user.session_version == old_version + 1
    assert client.get(reverse("myinfo")).status_code == 200

    # 配色提交后回到外观面板并生效
    theme_key = themes.options()[0]["key"]
    themed = client.post(reverse("myinfo"), {"action": "theme", "theme": theme_key})
    assert themed.status_code == 200
    themed_html = themed.content.decode("utf-8")
    assert _active_pane(themed_html) == "profilePane-appearance"
    assert "界面配色已切换为" in themed_html
    assert themes.user_choice(user.id) == theme_key

    # 用户名修改仍走原 profile 动作并回到账号面板
    renamed = client.post(reverse("myinfo"), {
        "action": "profile", "user_name": "settings_user2",
        "old_pass": "new-pass-456", "new_pass": "", "new_pass2": "",
    })
    assert renamed.status_code == 200
    renamed_html = renamed.content.decode("utf-8")
    assert "保存成功" in renamed_html
    assert _active_pane(renamed_html) == "profilePane-account"
    assert OAUser.objects.filter(pk=user.id, username="settings_user2").exists()


def test_site_settings_architecture_tabs_and_active_section_restore(db):
    rbac.save_group("settings_site_admin", "站点管理员", {"site.manage", "sysinfo.view"})
    admin = OAUser.objects.create(username="settings_admin")
    rbac.set_user_group(admin.id, "settings_site_admin")
    client = _session_client(admin.id)

    page = client.get(reverse("site_settings"))
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "app-settings-nav" in html
    assert _active_pane(html) == "sitePane-basic"
    for pane in (
        "sitePane-basic", "sitePane-theme", "sitePane-logo", "sitePane-login",
        "sitePane-signing",
    ):
        assert 'id="%s"' % pane in html
    assert html.count('enctype="multipart/form-data"') >= 2

    login = client.get(reverse("site_settings") + "?tab=login").content.decode("utf-8")
    assert _active_pane(login) == "sitePane-login"

    # 上传失败时仍停留在 Logo 面板
    failed_logo = client.post(reverse("site_settings"), {"action": "logo"})
    assert failed_logo.status_code == 200
    failed_html = failed_logo.content.decode("utf-8")
    assert _active_pane(failed_html) == "sitePane-logo"
    assert "app-alert" in failed_html or "alert" in failed_html

    # 配色提交后回到配色面板
    theme_key = themes.site_default()
    themed = client.post(reverse("site_settings"), {"action": "theme", "theme": theme_key})
    assert themed.status_code == 200
    themed_html = themed.content.decode("utf-8")
    assert _active_pane(themed_html) == "sitePane-theme"
    assert "站点配色已更新" in themed_html

    # 登录页背景提交后回到登录面板
    preset = next(iter(siteconfig.PRESET_BACKGROUNDS))
    bg = client.post(reverse("site_settings"), {"action": "bg_preset", "preset": preset})
    assert bg.status_code == 200
    bg_html = bg.content.decode("utf-8")
    assert _active_pane(bg_html) == "sitePane-login"
    assert "登录页背景已更新" in bg_html
