"""OAuth 应用网页管理集成用例：权限、密钥一次显示/轮换、scope 实时收窄、授权/令牌吊销与审计。

    pytest -m integration tests/test_oauth_admin_integration.py
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from io import StringIO

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from core import oauth, rbac
from core.api.auth import hash_token
from core.auth import populate_session
from core.models import Doc, OAUser, OAuthClient, OAuthGrant, OAuthToken, SystemLog
from core.oauth import DEVICE_GRANT_TYPE

pytestmark = pytest.mark.integration


def _client(token: str | None = None) -> Client:
    client = Client(HTTP_HOST="localhost")
    if token:
        client.defaults["HTTP_AUTHORIZATION"] = "Bearer " + token
    return client


def _session_client(uid: int) -> Client:
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _group(key: str, label: str, perms: set[str]) -> None:
    rbac.save_group(key, label, perms)
    rbac.bust_cache()


def _json(response) -> dict:
    return json.loads(response.content.decode("utf-8"))


def _device_token(client_id: str, scope: str, user_client: Client) -> str:
    start = _client().post(reverse("oauth_device_authorization"), {
        "client_id": client_id, "scope": scope,
    })
    assert start.status_code == 200, start.content
    payload = _json(start)
    user_client.post(reverse("oauth_device"), {
        "user_code": payload["user_code"], "action": "approve",
    })
    token = _client().post(reverse("oauth_token"), {
        "grant_type": DEVICE_GRANT_TYPE, "client_id": client_id,
        "device_code": payload["device_code"],
    })
    assert token.status_code == 200, token.content
    return _json(token)["access_token"]


def _setup_user(username: str, group_perms: set[str]) -> OAUser:
    key = "grp_" + username
    _group(key, username, group_perms)
    user = OAUser.objects.create(username=username)
    rbac.set_user_group(user.id, key)
    return user


def test_oauth_admin_requires_permission_and_page_tabs(db):
    _group("oauth_admin_user", "普通用户", {"docs.view"})
    user = OAUser.objects.create(username="__oauth_plain__")
    rbac.set_user_group(user.id, "oauth_admin_user")
    client = _session_client(user.id)
    assert client.get(reverse("oauth_clients")).status_code == 403
    assert client.get(reverse("oauth_client_new")).status_code == 403
    seed = OAuthClient.objects.get(client_id="oa-content-bridge")
    assert client.get(reverse("oauth_client_edit", args=[seed.id])).status_code == 403

    _group("oauth_admin_root", "授权管理员", {"api.manage"})
    admin = OAUser.objects.create(username="__oauth_root__")
    rbac.set_user_group(admin.id, "oauth_admin_root")
    admin_client = _session_client(admin.id)
    page = admin_client.get(reverse("oauth_clients"))
    assert page.status_code == 200
    body = page.content.decode("utf-8")
    assert "OAuth 应用" in body and "OA 编发助手" in body
    assert reverse("api_tokens") in body and reverse("oauth_client_new") in body
    # API 管理页与 OAuth 页共享页内分区标签
    tokens_page = admin_client.get(reverse("api_tokens")).content.decode("utf-8")
    assert reverse("oauth_clients") in tokens_page
    new_page = admin_client.get(reverse("oauth_client_new"))
    assert new_page.status_code == 200
    assert 'value="docs.read"' in new_page.content.decode("utf-8")


def test_oauth_web_create_edit_rotate_and_scope_narrowing_is_immediate(db):
    _group("oauth_web_admin", "OAuth 管理", {"api.manage"})
    admin = OAUser.objects.create(username="__oauth_webadm__")
    rbac.set_user_group(admin.id, "oauth_web_admin")
    admin_client = _session_client(admin.id)

    # 机密客户端：创建后密钥只显示一次
    resp = admin_client.post(reverse("oauth_client_new"), {
        "action": "create",
        "name": "Web 机密应用",
        "client_id": "web-conf",
        "is_public": "0",
        "scopes": ["docs.read"],
        "redirect_uris": "http://localhost/cb\n",
    })
    assert resp.status_code == 200, resp.content
    body = resp.content.decode("utf-8")
    match = re.search(r"oa_cs_[A-Za-z0-9_-]+", body)
    assert match, "创建机密客户端必须一次性展示密钥"
    secret = match.group(0)
    created = OAuthClient.objects.get(client_id="web-conf")
    assert created.is_public is False and created.name == "Web 机密应用"
    assert created.secret_hash == hash_token(secret)
    assert created.redirect_uris == ["http://localhost/cb"]
    assert SystemLog.objects.filter(
        category="api", action="oauth.client.create",
        target_id=created.id, target_type="oauth_client",
    ).exists()
    log = SystemLog.objects.filter(action="oauth.client.create").latest("id")
    assert secret not in log.summary and secret not in json.dumps(log.detail)

    edit = admin_client.get(reverse("oauth_client_edit", args=[created.id]))
    assert edit.status_code == 200
    assert secret not in edit.content.decode("utf-8")

    # 非法 scope / 非法回调地址被表单拦截
    bad_scope = admin_client.post(reverse("oauth_client_new"), {
        "action": "create", "name": "坏 scope", "is_public": "1",
        "scopes": ["docs.write"],
    })
    assert "未知 scope" in bad_scope.content.decode("utf-8")
    assert not OAuthClient.objects.filter(name="坏 scope").exists()
    bad_redirect = admin_client.post(reverse("oauth_client_new"), {
        "action": "create", "name": "坏回调", "is_public": "1",
        "scopes": ["docs.read"], "redirect_uris": "ftp://evil/cb",
    })
    assert "http/https" in bad_redirect.content.decode("utf-8")
    assert not OAuthClient.objects.filter(name="坏回调").exists()

    # 密钥轮换：新密钥只显示一次，旧密钥立即失效
    rotated = admin_client.post(
        reverse("oauth_client_edit", args=[created.id]), {"action": "rotate_secret"}
    )
    assert rotated.status_code == 200
    new_secret = re.search(r"oa_cs_[A-Za-z0-9_-]+", rotated.content.decode("utf-8")).group(0)
    assert new_secret != secret
    created.refresh_from_db()
    assert created.secret_hash == hash_token(new_secret)
    with pytest.raises(oauth.OAuthError):
        oauth.verify_client("web-conf", secret)
    assert oauth.verify_client("web-conf", new_secret).pk == created.id

    # 公开客户端 + 设备码：收窄客户端允许 scope 对既有 access token 立即生效
    _group("oauth_web_rep", "OAuth 网页用户", {"docs.view"})
    user = OAUser.objects.create(username="__oauth_webusr__")
    rbac.set_user_group(user.id, "oauth_web_rep")
    doc = Doc.objects.create(
        title="OAuth 网页测试稿", content="<p>正文</p>", reporter=user,
        platform_id="standard", status=1, ver=1, submitted_at=datetime.now(),
    )
    resp = admin_client.post(reverse("oauth_client_new"), {
        "action": "create", "name": "公开应用", "client_id": "web-public",
        "is_public": "1", "scopes": ["docs.read", "docs.text"],
    })
    assert resp.status_code == 200
    public = OAuthClient.objects.get(client_id="web-public")
    assert public.is_public is True and public.secret_hash == ""
    user_client = _session_client(user.id)
    access = _device_token("web-public", "docs.read docs.text", user_client)
    api = _client(access)
    assert api.get("/api/v1/docs").status_code == 200
    assert api.get("/api/v1/docs/%d/content" % doc.id).status_code == 200

    updated = admin_client.post(
        reverse("oauth_client_edit", args=[public.id]),
        {
            "action": "update", "name": "公开应用（收窄）",
            "scopes": ["docs.read"], "redirect_uris": "",
        },
    )
    assert updated.status_code == 302
    public.refresh_from_db()
    assert public.name == "公开应用（收窄）" and public.allowed_scopes == "docs.read"
    # 既有 access token 不再拥有 docs.text
    assert api.get("/api/v1/docs").status_code == 200
    assert api.get("/api/v1/docs/%d/content" % doc.id).status_code == 403

    # 公开客户端不能轮换密钥
    resp = admin_client.post(
        reverse("oauth_client_edit", args=[public.id]), {"action": "rotate_secret"}
    )
    assert "公开客户端不使用密钥" in resp.content.decode("utf-8")

    # 停用：令牌立即 401 且库里已吊销；重新启用不会复活旧令牌
    resp = admin_client.post(
        reverse("oauth_client_edit", args=[public.id]), {"action": "toggle"}
    )
    assert resp.status_code == 302 and "msg=disabled" in resp["Location"]
    public.refresh_from_db()
    assert public.enabled is False
    assert not OAuthToken.objects.filter(client=public, revoked=False).exists()
    assert api.get("/api/v1/docs").status_code == 401
    admin_client.post(reverse("oauth_client_edit", args=[public.id]), {"action": "toggle"})
    public.refresh_from_db()
    assert public.enabled is True
    assert api.get("/api/v1/docs").status_code == 401

    # 授权与令牌查看/吊销
    new_access = _device_token("web-public", "docs.read", user_client)
    assert _client(new_access).get("/api/v1/docs").status_code == 200
    grant = OAuthGrant.objects.get(user=user, client=public)
    token_row = OAuthToken.objects.get(access_hash=hash_token(new_access))
    page = admin_client.get(reverse("oauth_client_edit", args=[public.id])).content.decode("utf-8")
    assert user.username in page and new_access not in page
    resp = admin_client.post(
        reverse("oauth_client_edit", args=[public.id]),
        {"action": "revoke_grant", "grant_id": str(grant.id)},
    )
    assert resp.status_code == 302 and "msg=grant_revoked" in resp["Location"]
    grant.refresh_from_db()
    assert grant.revoked_at is not None
    assert _client(new_access).get("/api/v1/docs").status_code == 401

    new_access2 = _device_token("web-public", "docs.read", user_client)
    token_row2 = OAuthToken.objects.get(access_hash=hash_token(new_access2))
    resp = admin_client.post(
        reverse("oauth_client_edit", args=[public.id]),
        {"action": "revoke_token", "token_id": str(token_row2.id)},
    )
    assert resp.status_code == 302 and "msg=token_revoked" in resp["Location"]
    assert _client(new_access2).get("/api/v1/docs").status_code == 401
    assert SystemLog.objects.filter(category="api", action="oauth.client.update").exists()
    assert SystemLog.objects.filter(category="api", action="oauth.client.rotate_secret").exists()
    assert SystemLog.objects.filter(category="api", action="oauth.client.disable").exists()
    assert SystemLog.objects.filter(category="api", action="oauth.grant.revoke").exists()
    assert SystemLog.objects.filter(category="api", action="oauth.grant.approve").exists()
    assert SystemLog.objects.filter(category="api", action="oauth.token.issue").exists()
    assert SystemLog.objects.filter(category="api", action="oauth.token.revoke").exists()
    assert token_row.id and token_row2.id


def test_oauth_cli_rotate_secret_and_revoke_actions(db):
    _group("oauth_cli_rotate", "CLI 用户", {"docs.view"})
    me = OAUser.objects.create(username="__oauth_clirot__")
    rbac.set_user_group(me.id, "oauth_cli_rotate")

    out = StringIO()
    call_command(
        "oauthclient", "create", "--name", "CLI 机密", "--client-id", "cli-conf",
        "--scope", "docs.read", "--redirect-uri", "http://localhost/cb",
        "--confidential", "--json", stdout=out,
    )
    first_secret = json.loads(out.getvalue())["secret"]

    out = StringIO()
    call_command("oauthclient", "rotate-secret", "cli-conf", "--json", stdout=out)
    payload = json.loads(out.getvalue())
    assert payload["secret"].startswith("oa_cs_") and payload["secret"] != first_secret
    with pytest.raises(oauth.OAuthError):
        oauth.verify_client("cli-conf", first_secret)
    assert oauth.verify_client("cli-conf", payload["secret"]).client_id == "cli-conf"

    out = StringIO()
    call_command("oauthclient", "list", "--json", stdout=out)
    item = next(
        row for row in json.loads(out.getvalue())["items"] if row["client_id"] == "cli-conf"
    )
    assert item["grant_count"] == 0 and item["active_token_count"] == 0

    # 公开客户端轮换密钥应由 CLI 报错
    with pytest.raises(Exception):
        call_command("oauthclient", "rotate-secret", "oa-content-bridge")
    assert SystemLog.objects.filter(
        category="api", action="oauth.client.rotate_secret", target_label="cli-conf"
    ).exists()
