"""site / theme 组迁入（真实库部分）：设置页、登录页、静态指纹与主题生效。"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client, override_settings

from core import siteconfig, themes
from core.models import OAUser
from tests.support import fetch_ok

pytestmark = pytest.mark.realdata


def test_site_settings_and_login_pages(admin_client):
    site_html = fetch_ok(admin_client, "/site/")
    assert "登录页背景" in site_html
    assert 'enctype="multipart/form-data"' in site_html
    login_html = Client(HTTP_HOST="localhost").get("/login/").content.decode("utf-8", "replace")
    assert "auth-page" in login_html, "登录页未使用品牌布局"


def test_static_assets_have_cache_fingerprint(admin_client):
    html = fetch_ok(admin_client, "/docs/")
    assert "app.css?v=" in html, "app.css 未带缓存指纹"
    assert "bs_ui.js?v=" in html, "bs_ui.js 未带缓存指纹"


def test_theme_resolve_priority(admin_client):
    """站点默认 → 用户覆盖 → 预览：三者优先级正确。"""
    user = OAUser.objects.order_by("id").first()
    if user is None:
        pytest.skip("库内没有账号")
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "site.yaml"
        src = Path(settings.SITE_CONFIG)
        if src.exists():
            shutil.copy(src, cfg)
        else:
            cfg.write_text(siteconfig.INIT_TEMPLATE, encoding="utf-8")
        with override_settings(SITE_CONFIG=cfg):
            siteconfig._CACHE.clear()
            try:
                themes.set_user_choice(user.id, "")
                siteconfig.set_site_values({"theme": "warm"})
                assert themes.resolve(user) == ("warm", False)

                themes.set_user_choice(user.id, "paper")
                assert themes.resolve(user) == ("paper", True)

                assert themes.resolve(user, preview="ink")[0] == "ink"

                themes.set_user_choice(user.id, "非法主题")
                assert themes.user_choice(user.id) == "paper", "非法值不应被保存"

                themes.set_user_choice(user.id, "")
                assert themes.user_choice(user.id) == ""
            finally:
                siteconfig._CACHE.clear()
                themes.set_user_choice(user.id, "")


def test_theme_applied_on_page(admin_client):
    html = fetch_ok(admin_client, "/docs/?theme=ink")
    assert 'data-theme="ink"' in html
    assert "--bs-primary-base" in html and "--app-navbar-gradient" in html
    assert "data-theme=" in fetch_ok(admin_client, "/manage/")
