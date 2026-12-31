"""OAuth 2.0 集成用例：设备码、授权码+PKCE、刷新轮换、撤销与管理命令。

    pytest -m integration tests/test_oauth_integration.py
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from io import StringIO
from urllib.parse import parse_qs, urlsplit

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from core import oauth, rbac
from core.api.auth import hash_token
from core.auth import populate_session
from core.oauth import DEVICE_GRANT_TYPE
from core.models import (
    Doc,
    OAUser,
    OAuthClient,
    OAuthCode,
    OAuthDeviceCode,
    OAuthGrant,
    OAuthToken,
)

pytestmark = pytest.mark.integration


def _client(token: str | None = None, **extra) -> Client:
    client = Client(HTTP_HOST="localhost", **extra)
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


def _doc(reporter: OAUser, title: str) -> Doc:
    return Doc.objects.create(
        title=title, content="<p>%s</p>" % title, reporter=reporter,
        platform_id="standard", status=1, ver=1, submitted_at=datetime.now(),
    )


def _json(response) -> dict:
    return json.loads(response.content.decode("utf-8"))


def _device_login(client_id: str, scope: str) -> tuple[dict, OAuthDeviceCode]:
    response = _client().post(reverse("oauth_device_authorization"), {
        "client_id": client_id, "scope": scope,
    })
    assert response.status_code == 200, response.content
    payload = _json(response)
    row = OAuthDeviceCode.objects.get(device_code_hash=hash_token(payload["device_code"]))
    return payload, row


def _token_request(**data):
    return Client(HTTP_HOST="localhost").post(reverse("oauth_token"), data)


def test_seed_extension_client_exists(db):
    client = OAuthClient.objects.get(client_id="oa-content-bridge")
    assert client.name == "OA 编发助手"
    assert client.is_public is True
    assert client.enabled is True
    assert client.allowed_scopes == "docs.read,docs.text"


def test_device_flow_login_and_scope_enforcement(db):
    _group("oauth_rep", "OAuth 记者", {"docs.view"})
    me = OAUser.objects.create(username="__oauth_me__")
    other = OAUser.objects.create(username="__oauth_other__")
    rbac.set_user_group(me.id, "oauth_rep")
    rbac.set_user_group(other.id, "oauth_rep")
    mine = _doc(me, "OAuth 我的稿")
    theirs = _doc(other, "OAuth 他人稿")
    secret, app = oauth.create_client(
        "设备码测试应用", ["docs.read", "docs.text", "rundowns.read"],
        redirect_uris=[], is_public=True, client_id="device-test-app",
    )
    assert secret == ""

    payload, row = _device_login("device-test-app", "docs.read docs.text rundowns.read")
    assert re.match(r"^[A-Z0-9]{4}-[A-Z0-9]{4}$", payload["user_code"])
    assert payload["interval"] == oauth.DEVICE_INTERVAL
    assert payload["verification_uri"].endswith("/oauth/device")
    assert row.status == "pending"

    # 未确认前轮询 → authorization_pending
    pending = _token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="device-test-app",
        device_code=payload["device_code"],
    )
    assert pending.status_code == 400
    assert _json(pending)["error"] == "authorization_pending"

    # 用户在 OA 页面看到客户端与 scope，并点击允许
    user_client = _session_client(me.id)
    page = user_client.get(reverse("oauth_device") + "?user_code=" + payload["user_code"])
    assert page.status_code == 200
    assert "设备码测试应用" in page.content.decode("utf-8")

    approved = user_client.post(reverse("oauth_device"), {
        "user_code": payload["user_code"], "action": "approve",
    })
    assert approved.status_code == 200
    assert "已允许该应用" in approved.content.decode("utf-8")
    row.refresh_from_db()
    assert row.status == "approved" and row.user_id == me.id
    # 记者没有 rundown.use，授予 scope 由权限交集裁剪
    assert row.granted_scopes == "docs.read,docs.text"
    grant = OAuthGrant.objects.get(user=me, client=app)
    assert grant.scopes == "docs.read,docs.text" and grant.revoked_at is None

    # 轮询换取令牌
    result = _token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="device-test-app",
        device_code=payload["device_code"],
    )
    assert result.status_code == 200, result.content
    tokens = _json(result)
    access, refresh = tokens["access_token"], tokens["refresh_token"]
    assert access.startswith("oa_at_") and refresh.startswith("oa_rt_")
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == 3600
    assert tokens["scope"] == "docs.read docs.text"
    # 只存哈希
    token_row = OAuthToken.objects.get(access_hash=hash_token(access))
    assert token_row.refresh_hash == hash_token(refresh)
    assert access not in token_row.scopes

    # 设备码只能消费一次
    again = _token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="device-test-app",
        device_code=payload["device_code"],
    )
    assert again.status_code == 400
    assert _json(again)["error"] == "invalid_grant"

    # access token 直接调用 API：可见范围随用户组，scope 不含 rundowns.read
    api = _client(access)
    listing = _json(api.get("/api/v1/docs"))
    assert listing["ok"] is True
    ids = {item["id"] for item in listing["data"]["items"]}
    assert mine.id in ids and theirs.id not in ids
    assert api.get("/api/v1/rundowns").status_code == 403
    # 原 ApiToken 接口不受影响
    assert api.get("/api/v1/themes").status_code == 200


def test_device_page_lists_effective_scopes_for_edit_only_group(db):
    _group("oauth_edit_only", "OAuth 仅编辑", {"docs.edit.own"})
    user = OAUser.objects.create(username="__oauth_edit_only__")
    rbac.set_user_group(user.id, "oauth_edit_only")
    rbac.bust_cache()

    payload, row = _device_login("oa-content-bridge", "docs.read docs.text")
    user_client = _session_client(user.id)
    page = user_client.get(reverse("oauth_device") + "?user_code=" + payload["user_code"])
    assert page.status_code == 200
    body = page.content.decode("utf-8")
    assert "稿件元数据" in body and "稿件正文" in body
    assert "当前账号没有可用于该应用的接口权限" not in body

    approved = user_client.post(reverse("oauth_device"), {
        "user_code": payload["user_code"], "action": "approve",
    })
    assert approved.status_code == 200
    assert "已允许该应用" in approved.content.decode("utf-8")
    row.refresh_from_db()
    assert set(row.granted_scopes.split(",")) == {"docs.read", "docs.text"}


def test_device_page_blocks_approval_without_usable_scopes(db):
    _group("oauth_no_read", "OAuth 无可读权限", {"templates.manage"})
    user = OAUser.objects.create(username="__oauth_no_read__")
    rbac.set_user_group(user.id, "oauth_no_read")
    rbac.bust_cache()

    payload, row = _device_login("oa-content-bridge", "docs.read docs.text")
    user_client = _session_client(user.id)
    page = user_client.get(reverse("oauth_device") + "?user_code=" + payload["user_code"])
    assert page.status_code == 200
    body = page.content.decode("utf-8")
    assert "当前账号没有可用于该应用的接口权限" in body
    assert re.search(r'value="approve"[^>]*disabled', body)

    approved = user_client.post(reverse("oauth_device"), {
        "user_code": payload["user_code"], "action": "approve",
    })
    assert approved.status_code == 200
    assert "当前账号没有可用于该应用的权限" in approved.content.decode("utf-8")
    row.refresh_from_db()
    assert row.status == "pending"


def test_device_flow_deny_expired_and_client_errors(db):
    oauth.create_client("设备拒绝测试", ["docs.read"], is_public=True, client_id="device-deny-app")
    payload, _row = _device_login("device-deny-app", "docs.read")
    me = OAUser.objects.create(username="__oauth_deny__")
    _group("oauth_deny", "OAuth 拒绝组", {"docs.view"})
    rbac.set_user_group(me.id, "oauth_deny")
    user_client = _session_client(me.id)
    denied = user_client.post(reverse("oauth_device"), {
        "user_code": payload["user_code"], "action": "deny",
    })
    assert denied.status_code == 200
    polled = _token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="device-deny-app",
        device_code=payload["device_code"],
    )
    assert polled.status_code == 400 and _json(polled)["error"] == "access_denied"

    # 过期设备码
    payload2, row2 = _device_login("device-deny-app", "docs.read")
    OAuthDeviceCode.objects.filter(pk=row2.pk).update(
        expires_at=datetime.now() - timedelta(seconds=1))
    expired = _token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="device-deny-app",
        device_code=payload2["device_code"],
    )
    assert expired.status_code == 400 and _json(expired)["error"] == "expired_token"

    # 客户端错误
    bad_client = _client().post(reverse("oauth_device_authorization"), {
        "client_id": "no-such-client", "scope": "docs.read",
    })
    assert bad_client.status_code == 401 and _json(bad_client)["error"] == "invalid_client"
    bad_scope = _client().post(reverse("oauth_device_authorization"), {
        "client_id": "device-deny-app", "scope": "docs.text",
    })
    assert bad_scope.status_code == 400 and _json(bad_scope)["error"] == "invalid_scope"
    bad_grant = _token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="wrong-app",
        device_code=payload2["device_code"],
    )
    assert bad_grant.status_code == 401 and _json(bad_grant)["error"] == "invalid_client"

    # 扩展 origin 预检与跨域调用（CSRF 豁免）
    cors_client = Client(HTTP_HOST="localhost", enforce_csrf_checks=True)
    origin = "moz-extension://4e4364e1-cd9a-48e1-b8f8-8def7df9605b"
    preflight = cors_client.options(
        reverse("oauth_token"), HTTP_ORIGIN=origin,
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
        HTTP_ACCESS_CONTROL_REQUEST_HEADERS="content-type",
    )
    assert preflight.status_code == 204
    assert preflight["Access-Control-Allow-Origin"] == origin
    assert "POST" in preflight["Access-Control-Allow-Methods"]
    cross = cors_client.post(
        reverse("oauth_device_authorization"),
        {"client_id": "device-deny-app", "scope": "docs.read"},
        HTTP_ORIGIN=origin,
    )
    assert cross.status_code == 200
    assert cross["Access-Control-Allow-Origin"] == origin
    assert cross["Cache-Control"] == "no-store"
    web_preflight = cors_client.options(
        reverse("oauth_token"), HTTP_ORIGIN="https://example.com",
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
    )
    assert web_preflight.status_code == 405
    assert "Access-Control-Allow-Origin" not in web_preflight


def test_oauth_json_body_size_limit(db):
    client = _client()
    big = {
        "client_id": "device-deny-app",
        "scope": "docs.read",
        "padding": "x" * 70000,
    }
    response = client.post(
        reverse("oauth_device_authorization"),
        data=json.dumps(big),
        content_type="application/json",
    )
    assert response.status_code == 413
    assert json.loads(response.content.decode("utf-8"))["error"] == "invalid_request"


def test_oauth_endpoint_ip_rate_limit(db):
    from django.test import override_settings

    oauth.create_client(
        "限流测试", ["docs.read"], is_public=True, client_id="rate-limit-app"
    )
    with override_settings(OAUTH_RATE_LIMIT_PER_MINUTE=1):
        client = _client()
        first = client.post(reverse("oauth_device_authorization"), {
            "client_id": "rate-limit-app", "scope": "docs.read",
        })
        assert first.status_code == 200
        limited = client.post(reverse("oauth_device_authorization"), {
            "client_id": "rate-limit-app", "scope": "docs.read",
        })
        assert limited.status_code == 429
        assert json.loads(limited.content.decode("utf-8"))["error"] == "temporarily_unavailable"


def test_authorization_code_pkce_flow(db):
    _group("oauth_pkce", "OAuth PKCE", {"docs.view"})
    me = OAUser.objects.create(username="__oauth_pkce__")
    rbac.set_user_group(me.id, "oauth_pkce")
    _doc(me, "PKCE 稿件")
    _secret, app = oauth.create_client(
        "PKCE 应用", ["docs.read", "docs.text"],
        redirect_uris=["http://localhost/callback"], is_public=True,
        client_id="pkce-app",
    )
    verifier = "verifier-" + "a" * 48
    challenge = oauth.pkce_challenge(verifier)
    params = {
        "response_type": "code", "client_id": "pkce-app",
        "redirect_uri": "http://localhost/callback",
        "scope": "docs.read docs.text", "state": "xyz",
        "code_challenge": challenge, "code_challenge_method": "S256",
    }
    user_client = _session_client(me.id)
    page = user_client.get(reverse("oauth_authorize"), params)
    assert page.status_code == 200
    body = page.content.decode("utf-8")
    assert "PKCE 应用" in body and "允许授权" in body

    denied = user_client.post(reverse("oauth_authorize"), {**params, "action": "deny"})
    assert denied.status_code == 302
    loc = urlsplit(denied["Location"])
    assert loc.scheme == "http" and loc.netloc == "localhost" and loc.path == "/callback"
    assert parse_qs(loc.query)["error"] == ["access_denied"]
    assert parse_qs(loc.query)["state"] == ["xyz"]

    approved = user_client.post(reverse("oauth_authorize"), {**params, "action": "approve"})
    assert approved.status_code == 302
    loc = urlsplit(approved["Location"])
    query = parse_qs(loc.query)
    assert query["state"] == ["xyz"]
    code = query["code"][0]
    assert code.startswith("oa_ac_")
    code_row = OAuthCode.objects.get(code_hash=hash_token(code))
    assert code_row.used_at is None and code_row.code_challenge == challenge
    assert OAuthGrant.objects.filter(user=me, client=app, revoked_at__isnull=True).exists()

    # 错误 verifier 失败，且授权码不会因此被消费
    bad = _token_request(
        grant_type="authorization_code", client_id="pkce-app", code=code,
        redirect_uri="http://localhost/callback", code_verifier="x" * 50,
    )
    assert bad.status_code == 400 and _json(bad)["error"] == "invalid_grant"
    code_row.refresh_from_db()
    assert code_row.used_at is None

    ok = _token_request(
        grant_type="authorization_code", client_id="pkce-app", code=code,
        redirect_uri="http://localhost/callback", code_verifier=verifier,
    )
    assert ok.status_code == 200, ok.content
    tokens = _json(ok)
    assert tokens["access_token"].startswith("oa_at_") and tokens["scope"] == "docs.read docs.text"
    assert _client(tokens["access_token"]).get("/api/v1/docs").status_code == 200

    # 授权码一次性
    reused = _token_request(
        grant_type="authorization_code", client_id="pkce-app", code=code,
        redirect_uri="http://localhost/callback", code_verifier=verifier,
    )
    assert reused.status_code == 400 and _json(reused)["error"] == "invalid_grant"

    # 未登记 redirect_uri / 缺少 PKCE 被拒绝
    bad_redirect = user_client.get(reverse("oauth_authorize"), {
        **params, "redirect_uri": "http://evil.example/cb",
    })
    assert bad_redirect.status_code == 400
    no_pkce = user_client.get(reverse("oauth_authorize"), {
        **{k: v for k, v in params.items() if k not in ("code_challenge", "code_challenge_method")},
    })
    assert no_pkce.status_code == 400


def test_confidential_client_and_cli_registration(db):
    _group("oauth_cli_user", "OAuth CLI 用户", {"docs.view"})
    me = OAUser.objects.create(username="__oauth_cli__")
    rbac.set_user_group(me.id, "oauth_cli_user")

    out = StringIO()
    call_command(
        "oauthclient", "create", "--name", "机密应用", "--client-id", "conf-app",
        "--scope", "docs.read", "--redirect-uri", "http://localhost/cb",
        "--confidential", "--json", stdout=out,
    )
    created = json.loads(out.getvalue())
    secret = created["secret"]
    assert created["client_id"] == "conf-app" and secret.startswith("oa_cs_")
    assert OAuthClient.objects.get(client_id="conf-app").is_public is False

    out = StringIO()
    call_command("oauthclient", "list", "--json", stdout=out)
    items = json.loads(out.getvalue())["items"]
    assert any(item["client_id"] == "conf-app" and item["is_public"] is False for item in items)
    assert any(item["client_id"] == "oa-content-bridge" for item in items)

    # 机密客户端不能走设备码流程（要求 public）
    device = _client().post(reverse("oauth_device_authorization"), {
        "client_id": "conf-app", "scope": "docs.read",
    })
    assert device.status_code == 400 and _json(device)["error"] == "unauthorized_client"

    # 授权码流程必须带 client_secret
    verifier = "conf-verifier-" + "b" * 40
    params = {
        "response_type": "code", "client_id": "conf-app",
        "redirect_uri": "http://localhost/cb", "scope": "docs.read",
        "state": "s1", "code_challenge": oauth.pkce_challenge(verifier),
        "code_challenge_method": "S256",
    }
    user_client = _session_client(me.id)
    approved = user_client.post(reverse("oauth_authorize"), {**params, "action": "approve"})
    code = parse_qs(urlsplit(approved["Location"]).query)["code"][0]
    no_secret = _token_request(
        grant_type="authorization_code", client_id="conf-app", code=code,
        redirect_uri="http://localhost/cb", code_verifier=verifier,
    )
    assert no_secret.status_code == 401 and _json(no_secret)["error"] == "invalid_client"
    wrong = _token_request(
        grant_type="authorization_code", client_id="conf-app", code=code,
        redirect_uri="http://localhost/cb", code_verifier=verifier,
        client_secret="wrong",
    )
    assert wrong.status_code == 401
    ok = _token_request(
        grant_type="authorization_code", client_id="conf-app", code=code,
        redirect_uri="http://localhost/cb", code_verifier=verifier,
        client_secret=secret,
    )
    assert ok.status_code == 200, ok.content

    # 停用客户端：既有 access token 立即失效、device_authorization 也失败
    access = _json(ok)["access_token"]
    assert _client(access).get("/api/v1/docs").status_code == 200
    call_command("oauthclient", "disable", "conf-app")
    assert _client(access).get("/api/v1/docs").status_code == 401
    disabled = _client().post(reverse("oauth_device_authorization"), {
        "client_id": "conf-app", "scope": "docs.read",
    })
    assert disabled.status_code == 401
    call_command("oauthclient", "enable", "conf-app")


def test_refresh_rotation_reuse_detection_and_revoke(db):
    _group("oauth_ref", "OAuth 刷新组", {"docs.view"})
    me = OAUser.objects.create(username="__oauth_refresh__")
    rbac.set_user_group(me.id, "oauth_ref")
    _doc(me, "刷新稿件")
    oauth.create_client("刷新应用", ["docs.read"], is_public=True, client_id="refresh-app")
    payload, _row = _device_login("refresh-app", "docs.read")
    user_client = _session_client(me.id)
    user_client.post(reverse("oauth_device"), {"user_code": payload["user_code"], "action": "approve"})
    tokens = _json(_token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="refresh-app",
        device_code=payload["device_code"],
    ))
    access, refresh = tokens["access_token"], tokens["refresh_token"]

    rotated_resp = _token_request(
        grant_type="refresh_token", client_id="refresh-app", refresh_token=refresh,
    )
    assert rotated_resp.status_code == 200, rotated_resp.content
    rotated = _json(rotated_resp)
    assert rotated["access_token"] != access and rotated["refresh_token"] != refresh
    new_access, new_refresh = rotated["access_token"], rotated["refresh_token"]
    # 旧令牌立即失效，新令牌可用
    assert _client(access).get("/api/v1/docs").status_code == 401
    assert _client(new_access).get("/api/v1/docs").status_code == 200

    # 旧 refresh 被复用：检测到泄露，吊销整条 family（新 access 也失效）
    reused = _token_request(
        grant_type="refresh_token", client_id="refresh-app", refresh_token=refresh,
    )
    assert reused.status_code == 400 and _json(reused)["error"] == "invalid_grant"
    assert _client(new_access).get("/api/v1/docs").status_code == 401
    family = OAuthToken.objects.filter(access_hash=hash_token(new_access)).values_list(
        "family_id", flat=True
    ).first()
    assert not OAuthToken.objects.filter(family_id=family, revoked=False).exists()

    # 重新授权后用 RFC 7009 撤销 refresh（整条 family 吊销）
    payload2, _row2 = _device_login("refresh-app", "docs.read")
    user_client.post(reverse("oauth_device"), {"user_code": payload2["user_code"], "action": "approve"})
    tokens2 = _json(_token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="refresh-app",
        device_code=payload2["device_code"],
    ))
    revoked = _client().post(reverse("oauth_revoke"), {
        "client_id": "refresh-app", "token": tokens2["refresh_token"],
    })
    assert revoked.status_code == 200 and _json(revoked) == {}
    assert _client(tokens2["access_token"]).get("/api/v1/docs").status_code == 401
    # 未知 token 也返回 200，避免探测
    assert _client().post(reverse("oauth_revoke"), {
        "client_id": "refresh-app", "token": "oa_rt_unknown",
    }).status_code == 200


def test_user_authorizations_page_and_revoke(db):
    _group("oauth_page", "OAuth 授权页", {"docs.view"})
    me = OAUser.objects.create(username="__oauth_page__")
    other = OAUser.objects.create(username="__oauth_page_other__")
    rbac.set_user_group(me.id, "oauth_page")
    rbac.set_user_group(other.id, "oauth_page")
    oauth.create_client("授权页应用", ["docs.read"], is_public=True, client_id="page-app")
    payload, _row = _device_login("page-app", "docs.read")
    user_client = _session_client(me.id)
    user_client.post(reverse("oauth_device"), {"user_code": payload["user_code"], "action": "approve"})
    tokens = _json(_token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="page-app",
        device_code=payload["device_code"],
    ))
    grant = OAuthGrant.objects.get(user=me, client__client_id="page-app")

    info = user_client.get(reverse("myinfo")).content.decode("utf-8")
    assert reverse("account_authorizations") in info
    page = user_client.get(reverse("account_authorizations"))
    assert page.status_code == 200
    body = page.content.decode("utf-8")
    assert "授权页应用" in body and "已授权" in body

    # 其他用户不能撤销别人的授权
    other_client = _session_client(other.id)
    denied = other_client.post(reverse("account_authorizations"), {
        "action": "revoke", "id": str(grant.id),
    })
    assert denied.status_code == 200
    assert "授权记录不存在" in denied.content.decode("utf-8")
    grant.refresh_from_db()
    assert grant.revoked_at is None
    assert _client(tokens["access_token"]).get("/api/v1/docs").status_code == 200

    # 本人撤销：授权记录与令牌立即失效
    revoked = user_client.post(reverse("account_authorizations"), {
        "action": "revoke", "id": str(grant.id),
    })
    assert revoked.status_code == 302
    grant.refresh_from_db()
    assert grant.revoked_at is not None
    assert _client(tokens["access_token"]).get("/api/v1/docs").status_code == 401
    after = user_client.get(reverse("account_authorizations")).content.decode("utf-8")
    assert "已撤销" in after
    # 撤销后旧 refresh 也失效
    refreshed = _token_request(
        grant_type="refresh_token", client_id="page-app", refresh_token=tokens["refresh_token"],
    )
    assert refreshed.status_code == 400 and _json(refreshed)["error"] == "invalid_grant"


def test_oauth_scope_follows_group_permissions(db):
    _group("oauth_dyn", "OAuth 动态组", {"docs.view"})
    me = OAUser.objects.create(username="__oauth_dyn__")
    rbac.set_user_group(me.id, "oauth_dyn")
    oauth.create_client("动态应用", ["docs.read"], is_public=True, client_id="dyn-app")
    payload, _row = _device_login("dyn-app", "docs.read")
    user_client = _session_client(me.id)
    user_client.post(reverse("oauth_device"), {"user_code": payload["user_code"], "action": "approve"})
    tokens = _json(_token_request(
        grant_type=DEVICE_GRANT_TYPE, client_id="dyn-app",
        device_code=payload["device_code"],
    ))
    api = _client(tokens["access_token"])
    assert api.get("/api/v1/docs").status_code == 200
    # 失去 docs.view 后，OAuth access token 的下一次请求立即 403
    _group("oauth_dyn", "OAuth 动态组", {"rundown.use"})
    assert api.get("/api/v1/docs").status_code == 403
