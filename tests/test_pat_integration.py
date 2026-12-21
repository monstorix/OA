"""个人访问令牌（PAT）集成用例：自助签发、组权限实时范围、生命周期与管理页。

    pytest -m integration tests/test_pat_integration.py
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac
from core.api.auth import hash_token
from core.auth import populate_session
from core.models import ApiToken, Doc, OAUser

pytestmark = pytest.mark.integration


def _client(token: str | None = None) -> Client:
    client = Client(HTTP_HOST="localhost")
    if token:
        client.defaults["HTTP_AUTHORIZATION"] = "Bearer " + token
    return client


def _body(response) -> dict:
    return json.loads(response.content.decode("utf-8"))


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


def _raw_token(response) -> str:
    match = re.search(r"oa_[A-Za-z0-9_-]+", response.content.decode("utf-8"))
    assert match, "页面必须一次性显示令牌明文"
    return match.group(0)


def test_pat_self_service_create_and_scope_visibility(db):
    _group("pat_rep", "PAT 记者", {"docs.view"})
    _group("pat_other", "PAT 其他", {"docs.view"})
    me = OAUser.objects.create(username="__pat_me__")
    other = OAUser.objects.create(username="__pat_other__")
    rbac.set_user_group(me.id, "pat_rep")
    rbac.set_user_group(other.id, "pat_other")
    mine = _doc(me, "我的稿件")
    theirs = _doc(other, "他人稿件")

    client = _session_client(me.id)
    info = client.get(reverse("myinfo")).content.decode("utf-8")
    assert reverse("account_tokens") in info

    page = client.get(reverse("account_tokens"))
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "签发新令牌" in html
    assert 'value="docs.read"' in html
    # 无对应网页权限的 scope 不出现在自助页
    assert 'value="rundowns.read"' not in html
    assert 'value="docs.deleted.read"' not in html

    response = client.post(reverse("account_tokens"), {
        "action": "create", "name": "个人脚本",
        "scopes": ["docs.read", "docs.text"], "days": "30",
    })
    assert response.status_code == 200
    raw = _raw_token(response)
    assert "明文仅显示一次" in response.content.decode("utf-8")

    token = ApiToken.objects.get(name="个人脚本")
    assert token.kind == ApiToken.KIND_PAT
    assert token.user_id == me.id
    assert token.token_hash == hash_token(raw)
    assert token.data_scope == {}
    assert token.expires_at is not None
    delta = token.expires_at - datetime.now()
    assert timedelta(days=29) < delta <= timedelta(days=31)

    api = _client(raw)
    listing = _body(api.get("/api/v1/docs"))
    assert listing["ok"] is True
    ids = {item["id"] for item in listing["data"]["items"]}
    assert mine.id in ids and theirs.id not in ids
    assert api.get("/api/v1/docs/%d/content" % mine.id).status_code == 200
    assert api.get("/api/v1/docs/%d/content" % theirs.id).status_code == 404

    # 超出本人网页权限的 scope 拒绝签发
    before = ApiToken.objects.count()
    response = client.post(reverse("account_tokens"), {
        "action": "create", "name": "越权", "scopes": ["docs.read", "rundowns.read"],
        "days": "30",
    })
    assert response.status_code == 200
    assert "无权签发" in response.content.decode("utf-8")
    assert ApiToken.objects.count() == before


def test_pat_scope_follows_group_permissions(db):
    _group("pat_dyn", "PAT 动态组", {"docs.view"})
    me = OAUser.objects.create(username="__pat_dyn_me__")
    other = OAUser.objects.create(username="__pat_dyn_other__")
    rbac.set_user_group(me.id, "pat_dyn")
    rbac.set_user_group(other.id, "pat_dyn")
    mine = _doc(me, "动态我的稿")
    theirs = _doc(other, "动态他人稿")

    client = _session_client(me.id)
    response = client.post(reverse("account_tokens"), {
        "action": "create", "name": "动态令牌",
        "scopes": ["docs.read", "docs.text"], "days": "30",
    })
    raw = _raw_token(response)
    api = _client(raw)

    # 默认 own：只能看本人稿件
    ids = {item["id"] for item in _body(api.get("/api/v1/docs"))["data"]["items"]}
    assert ids == {mine.id}

    # 组权限升为全站：同一 PAT 下一次请求即看到全部
    _group("pat_dyn", "PAT 动态组", {"docs.view", "search.scope.all"})
    ids = {item["id"] for item in _body(api.get("/api/v1/docs"))["data"]["items"]}
    assert {mine.id, theirs.id} <= ids

    # 组失去 docs.view：docs.read 立刻 403
    _group("pat_dyn", "PAT 动态组", {"search.scope.all"})
    assert api.get("/api/v1/docs").status_code == 403

    # 授予 rundown.use 后允许签发 rundowns.read；撤销后同一令牌立刻 403
    _group("pat_dyn", "PAT 动态组", {"docs.view", "rundown.use"})
    response = client.post(reverse("account_tokens"), {
        "action": "create", "name": "串联单令牌",
        "scopes": ["docs.read", "rundowns.read"], "days": "30",
    })
    raw_rundown = _raw_token(response)
    rundown_api = _client(raw_rundown)
    assert rundown_api.get("/api/v1/rundowns").status_code == 200
    _group("pat_dyn", "PAT 动态组", {"docs.view"})
    assert rundown_api.get("/api/v1/rundowns").status_code == 403


def test_pat_expiry_inactive_user_and_password_change(db):
    _group("pat_life", "PAT 生命周期", {"docs.view"})
    me = OAUser.objects.create(username="__pat_life__")
    rbac.set_user_group(me.id, "pat_life")
    _doc(me, "生命周期稿")
    client = _session_client(me.id)
    response = client.post(reverse("account_tokens"), {
        "action": "create", "name": "生命周期令牌",
        "scopes": ["docs.read"], "days": "30",
    })
    raw = _raw_token(response)
    token = ApiToken.objects.get(name="生命周期令牌")
    api = _client(raw)

    # 改密 / 强制下线不吊销 PAT
    OAUser.objects.filter(pk=me.id).update(password="x" * 20, session_version=1)
    rbac.bust_cache()
    assert api.get("/api/v1/docs").status_code == 200

    # 账号停用立即 401
    OAUser.objects.filter(pk=me.id).update(is_active=False)
    assert api.get("/api/v1/docs").status_code == 401
    OAUser.objects.filter(pk=me.id).update(is_active=True)
    assert api.get("/api/v1/docs").status_code == 200

    # 到期 401
    ApiToken.objects.filter(pk=token.id).update(
        expires_at=datetime.now() - timedelta(seconds=1))
    assert api.get("/api/v1/docs").status_code == 401


def test_pat_rotate_revoke_default_days_and_ownership(db):
    _group("pat_own", "PAT 归属", {"docs.view"})
    a = OAUser.objects.create(username="__pat_owner_a__")
    b = OAUser.objects.create(username="__pat_owner_b__")
    rbac.set_user_group(a.id, "pat_own")
    rbac.set_user_group(b.id, "pat_own")
    _doc(a, "归属稿")
    client_a = _session_client(a.id)

    # 不传天数时按默认 90 天
    response = client_a.post(reverse("account_tokens"), {
        "action": "create", "name": "默认有效期", "scopes": ["docs.read"],
    })
    raw = _raw_token(response)
    token = ApiToken.objects.get(name="默认有效期")
    delta = token.expires_at - datetime.now()
    assert timedelta(days=89) < delta <= timedelta(days=91)

    # 天数越界被拒绝
    response = client_a.post(reverse("account_tokens"), {
        "action": "create", "name": "非法有效期", "scopes": ["docs.read"], "days": "999",
    })
    assert "有效期应在 1-365 天之间" in response.content.decode("utf-8")
    assert not ApiToken.objects.filter(name="非法有效期").exists()

    # 他人的令牌不能轮换或吊销
    client_b = _session_client(b.id)
    response = client_b.post(reverse("account_tokens"), {
        "action": "rotate", "id": str(token.id),
    })
    assert "不存在或无权操作" in response.content.decode("utf-8")
    assert _client(raw).get("/api/v1/docs").status_code == 200
    response = client_b.post(reverse("account_tokens"), {
        "action": "revoke", "id": str(token.id),
    })
    assert "不存在或无权操作" in response.content.decode("utf-8")
    token.refresh_from_db()
    assert token.revoked is False

    # 本人轮换：旧明文失效
    response = client_a.post(reverse("account_tokens"), {
        "action": "rotate", "id": str(token.id),
    })
    new_raw = _raw_token(response)
    assert new_raw != raw
    assert _client(raw).get("/api/v1/docs").status_code == 401
    assert _client(new_raw).get("/api/v1/docs").status_code == 200

    # 本人吊销
    response = client_a.post(reverse("account_tokens"), {
        "action": "revoke", "id": str(token.id),
    })
    assert response.status_code == 302
    token.refresh_from_db()
    assert token.revoked is True
    assert _client(new_raw).get("/api/v1/docs").status_code == 401


def test_admin_sees_pat_but_cannot_edit_only_revoke(db):
    _group("pat_adm_user", "PAT 用户", {"docs.view"})
    _group("pat_adm_admin", "PAT 管理员", {"docs.view", "api.manage"})
    user = OAUser.objects.create(username="__pat_adm_user__")
    admin = OAUser.objects.create(username="__pat_adm_admin__")
    rbac.set_user_group(user.id, "pat_adm_user")
    rbac.set_user_group(admin.id, "pat_adm_admin")
    _doc(user, "管理员查看稿")

    user_client = _session_client(user.id)
    response = user_client.post(reverse("account_tokens"), {
        "action": "create", "name": "管理员可见PAT",
        "scopes": ["docs.read"], "days": "30",
    })
    raw = _raw_token(response)
    token = ApiToken.objects.get(name="管理员可见PAT")

    admin_client = _session_client(admin.id)
    html = admin_client.get(reverse("api_tokens")).content.decode("utf-8")
    assert "管理员可见PAT" in html
    assert "__pat_adm_user__" in html and "个人令牌" in html

    # 管理员不能进入编辑页
    response = admin_client.get(reverse("api_token_edit", args=[token.id]))
    assert response.status_code == 302
    assert "msg=pat_managed" in response["Location"]

    # 管理员可以吊销
    response = admin_client.post(reverse("api_tokens"), {
        "action": "revoke", "target": str(token.id),
    })
    assert response.status_code == 302
    token.refresh_from_db()
    assert token.revoked is True
    assert _client(raw).get("/api/v1/docs").status_code == 401
