"""API 凭据表单页布局契约：静态令牌签发/编辑与 OAuth 应用登记/编辑统一壳层。"""

from __future__ import annotations

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PAGES = (
    "api_token_new.html",
    "api_token_edit.html",
    "oauth_client_new.html",
    "oauth_client_edit.html",
)


def _read(*parts: str) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.unit
def test_credential_form_pages_share_two_column_shell_and_tabs():
    for name in PAGES:
        html = _read("templates", "users", name)
        assert "app-form-layout" in html, name
        assert "app-form-aside" in html, name
        assert "配置摘要" in html, name
        assert "users/_api_tabs.html" in html, name
        assert "app-page-headline" in html, name
        # 页头副标题只能有一处且位于页头内
        assert html.count("app-page-sub") == 1, name


@pytest.mark.unit
def test_token_forms_share_partial_and_preserve_fields():
    partial = _read("templates", "users", "_api_token_form.html")
    scope = _read("templates", "users", "_scope_checks.html")
    assert "users/_scope_checks.html" in partial
    assert 'name="scopes"' in scope
    assert "app-scope-option" in scope
    for field in (
        'name="name"', 'name="expires"', 'name="docs_mode"', 'name="reporter_ids"',
        'name="tag_ids"', 'name="types"', 'name="statuses"', 'name="pool"',
        'name="rundown_mode"', 'name="colnames"', 'name="rundown_ids"',
    ):
        assert field in partial, field
    # 分节与范围区块替代嵌套卡片
    assert partial.count("app-form-section") >= 3
    assert "app-form-block" in partial
    assert 'class="card' not in partial
    for name in ("api_token_new.html", "api_token_edit.html"):
        html = _read("templates", "users", name)
        assert "users/_api_token_form.html" in html
        assert "app-form-actions" in html
        assert "users/_api_token_help.html" in html
    edit = _read("templates", "users", "api_token_edit.html")
    assert "维护操作" in edit and "轮换明文" in edit and "吊销令牌" in edit
    assert "权限与可见范围" in edit


@pytest.mark.unit
def test_oauth_forms_share_partial_and_preserve_fields():
    partial = _read("templates", "users", "_oauth_client_form.html")
    assert "users/_scope_checks.html" in partial
    for field in (
        'name="name"', 'name="client_id"', 'name="is_public"',
        'name="redirect_uris"', "editing",
    ):
        assert field in partial, field
    assert partial.count("app-form-section") >= 3
    assert 'class="card' not in partial
    for name in ("oauth_client_new.html", "oauth_client_edit.html"):
        html = _read("templates", "users", name)
        assert "users/_oauth_client_form.html" in html
        assert "app-form-actions" in html
        assert "users/_oauth_help.html" in html
    edit = _read("templates", "users", "oauth_client_edit.html")
    for action in ("toggle", "rotate_secret", "revoke_tokens", "revoke_grants"):
        assert 'value="%s"' % action in edit
    assert "维护操作" in edit and "用户授权" in edit and "最近令牌" in edit
    list_html = _read("templates", "users", "oauth_clients.html")
    assert "users/_oauth_help.html" in list_html and '#oauthHelp' in list_html


@pytest.mark.unit
def test_credential_form_shell_css_is_defined_with_bs6_range_breakpoint():
    css = _read("static", "app.css")
    for selector in (
        ".app-form-layout", ".app-form-aside", ".app-form-section",
        ".app-form-actions", ".app-form-block", ".app-scope-option",
        ".app-kv-list",
    ):
        assert selector in css, selector
    block = css[css.index("/* ---------- API 凭据表单页统一壳层"):]
    assert "@media (width < 1024px)" in block
    assert not re.search(r"@media[^{]*(?:max-width|min-width)\s*:", block)
