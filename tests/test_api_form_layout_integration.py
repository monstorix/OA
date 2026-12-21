"""API 凭据表单页布局集成验证：四个签发/编辑/登记页共用统一壳层并可正常渲染。"""

from __future__ import annotations

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import oauth, rbac
from core.api.tokens import create_token
from core.auth import populate_session
from core.models import OAUser

pytestmark = pytest.mark.integration


def _session_client(uid: int) -> Client:
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def test_four_credential_form_pages_render_unified_shell(db):
    rbac.save_group("api_layout_admin", "API 布局管理员", {"api.manage"})
    admin = OAUser.objects.create(username="api_layout_admin")
    rbac.set_user_group(admin.id, "api_layout_admin")
    rbac.bust_cache()
    client = _session_client(admin.id)

    _raw, token = create_token("布局摘要令牌", ["docs.read", "docs.text"])
    _secret, client_row = oauth.create_client(
        "布局摘要应用", ["docs.read"], redirect_uris=["http://localhost/cb"],
        is_public=False, client_id="layout-demo",
    )

    cases = (
        (reverse("api_token_new"), "api_token_new", "待签发", "配置摘要"),
        (reverse("api_token_edit", args=[token.id]), "api_token_edit", "有效", "编辑令牌"),
        (reverse("oauth_client_new"), "oauth_client_new", "待登记", "登记 OAuth 应用"),
        (reverse("oauth_client_edit", args=[client_row.id]), "oauth_client_edit", "启用", "编辑 OAuth 应用"),
    )
    for url, name, expected_status, expected_title in cases:
        response = client.get(url)
        assert response.status_code == 200, (url, response.status_code)
        html = response.content.decode("utf-8")
        assert expected_title in html, url
        assert expected_status in html, url
        assert "app-form-layout" in html and "app-form-aside" in html, url
        assert "app-form-section" in html and "app-form-actions" in html, url
        assert "配置摘要" in html and "app-form-layout" in html, url
        # 页内分区标签在四页一致出现，且当前分区高亮
        assert 'aria-label="API 管理分区"' in html, url
        assert 'aria-current="page"' in html, url
        # 接口说明入口与帮助按钮在四页一致
        assert reverse("api_docs") in html, url

    # 编辑页侧栏维护操作与摘要信息
    token_edit = client.get(reverse("api_token_edit", args=[token.id])).content.decode("utf-8")
    assert "维护操作" in token_edit and "轮换明文" in token_edit
    assert 'value="rotate"' in token_edit and 'value="revoke"' in token_edit
    assert "布局摘要令牌" in token_edit
    oauth_edit = client.get(reverse("oauth_client_edit", args=[client_row.id])).content.decode("utf-8")
    assert "维护操作" in oauth_edit and "轮换密钥" in oauth_edit
    assert "layout-demo" in oauth_edit and "布局摘要应用" in oauth_edit
    assert "用户授权" in oauth_edit and "最近令牌" in oauth_edit
    # 新建页不出现编辑专属维护动作
    token_new = client.get(reverse("api_token_new")).content.decode("utf-8")
    assert 'value="rotate"' not in token_new and 'value="revoke"' not in token_new
    oauth_new = client.get(reverse("oauth_client_new")).content.decode("utf-8")
    assert 'value="rotate_secret"' not in oauth_new and 'value="toggle"' not in oauth_new
