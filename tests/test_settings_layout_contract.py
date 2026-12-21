"""设置页布局契约：个人页与站点设置统一采用「分类导航 + 单面板」结构。"""

from __future__ import annotations

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts: str) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.unit
def test_personal_settings_uses_grouped_navigation_and_single_panel_shell():
    html = _read("templates", "account", "myinfo.html")
    assert "app-settings-nav" in html
    assert 'aria-label="个人设置分类"' in html
    tabs = re.findall(
        r'id="(profileTab-[a-z]+)"[^>]*data-bs-toggle="tab"[^>]*data-bs-target="#(profilePane-[a-z-]+)"',
        html,
        re.S,
    )
    assert tabs == [
        ("profileTab-account", "profilePane-account"),
        ("profileTab-security", "profilePane-security"),
        ("profileTab-appearance", "profilePane-appearance"),
        ("profileTab-access", "profilePane-access"),
    ]
    for tab_id, pane_id in tabs:
        assert 'id="%s"' % pane_id in html
        assert 'aria-labelledby="%s"' % tab_id in html
    # 四类设置各自有明确表单动作，令牌/授权入口保留在开放接入面板
    for action in ('value="profile"', 'value="password"', 'value="sq"', 'value="theme"'):
        assert action in html
    assert "url 'account_tokens'" in html
    assert "url 'account_authorizations'" in html
    # 账号资料/密码/密保的表单校验与密码策略不退化
    assert html.count("data-bs-validate") >= 3
    assert html.count("novalidate") >= 3
    assert 'data-match="#mi-np1"' in html
    assert 'minlength="8"' in html and 'maxlength="64"' in html
    # 身份摘要卡与设置图标仅在壳层内使用
    assert "app-profile-avatar" in html and "app-profile-meta" in html
    assert "app-settings-icon" in html


@pytest.mark.unit
def test_site_settings_uses_same_grouped_navigation_shell():
    html = _read("templates", "users", "site.html")
    assert "app-settings-nav" in html
    assert 'aria-label="站点设置分类"' in html
    tabs = re.findall(
        r'id="(siteTab-[a-z]+)"[^>]*data-bs-toggle="tab"[^>]*data-bs-target="#(sitePane-[a-z-]+)"',
        html,
        re.S,
    )
    assert tabs == [
        ("siteTab-basic", "sitePane-basic"),
        ("siteTab-theme", "sitePane-theme"),
        ("siteTab-logo", "sitePane-logo"),
        ("siteTab-login", "sitePane-login"),
        ("siteTab-signing", "sitePane-signing"),
    ]
    for tab_id, pane_id in tabs:
        assert 'id="%s"' % pane_id in html
        assert 'aria-labelledby="%s"' % tab_id in html
    for action in (
        'value="info"', 'value="theme"', 'value="logo"', 'value="logo_clear"',
        'value="bg_preset"', 'value="bg_upload"', 'value="bg_clear"',
    ):
        assert action in html
    assert html.count('enctype="multipart/form-data"') >= 2
    assert "登录页背景" in html


@pytest.mark.unit
def test_settings_shell_css_is_defined_and_uses_bs6_range_media_queries():
    css = _read("static", "app.css")
    for selector in (".app-settings-nav", ".app-profile-avatar", ".app-settings-icon"):
        assert selector in css
    assert ".app-settings-nav .nav-link" in css
    settings_block = css[css.index("/* ---------- 设置页统一壳层"):]
    assert "@media (width < 768px)" in settings_block
    assert not re.search(r"@media[^{]*(?:max-width|min-width)\s*:", settings_block)
