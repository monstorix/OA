"""口令哈希与校验（纯逻辑，不连库）。"""

from __future__ import annotations

import hashlib

import pytest
from django.conf import settings
from django.contrib.auth import (
    BACKEND_SESSION_KEY,
    HASH_SESSION_KEY,
    SESSION_KEY,
    authenticate,
    login,
)
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import RequestFactory

from core import auth
from core.models import OAUser

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _fast_bcrypt(monkeypatch):
    """测试用最低 cost，避免每个用例几百毫秒。"""
    monkeypatch.setattr(settings, "PASSWORD_BCRYPT_ROUNDS", 4)


def test_hash_password_uses_pbkdf2():
    stored = auth.hash_password("secret-pass")
    assert stored.startswith("pbkdf2_sha256$")


def test_verify_pbkdf2_roundtrip():
    stored = auth.hash_password("secret-pass")
    assert auth.verify_password("secret-pass", stored) is True
    assert auth.verify_password("wrong-pass", stored) is False


def test_verify_legacy_md5_is_case_insensitive():
    stored = "legacy_md5$" + hashlib.md5(b"secret-pass").hexdigest().upper()
    assert auth.verify_password("secret-pass", stored) is True
    assert auth.verify_password("secret-pass", "legacy_md5$" + stored[len("legacy_md5$"):].lower()) is True
    assert auth.verify_password("wrong-pass", stored) is False


def test_verify_legacy_bcrypt_2a():
    import bcrypt

    raw = bcrypt.hashpw(b"secret-pass", bcrypt.gensalt(rounds=4)).decode("ascii")
    stored = "bcrypt_2a$" + raw
    assert auth.verify_password("secret-pass", stored) is True
    assert auth.verify_password("wrong-pass", stored) is False


def test_security_answer_uses_password_hash_and_accepts_legacy_md5():
    from core.account_views import answer_hash, verify_answer

    stored = answer_hash("  Zhang San ")
    assert stored.startswith("pbkdf2_sha256$")
    assert "zhangsan" not in stored.lower()
    assert verify_answer("Zhang San", stored) is True
    assert verify_answer("zhang san", stored) is True
    assert verify_answer("李四", stored) is False

    legacy = hashlib.md5(b"zhangsan").hexdigest().upper()
    assert verify_answer("Zhang San", legacy) is True
    assert verify_answer("Li Si", legacy) is False


@pytest.mark.parametrize(
    "raw,stored",
    [("", "x"), ("x", ""), ("x", "not-a-hash"), ("x", "z" * 32)],
)
def test_verify_invalid_returns_false(raw, stored):
    assert auth.verify_password(raw, stored) is False


def test_session_auth_hash_changes_with_password_or_version():
    user = OAUser(id=7, username="u", password="hash-a", session_version=0)
    before = user.get_session_auth_hash()

    user.password = "hash-b"
    assert user.get_session_auth_hash() != before, "改密后会话 hash 必须变化"

    user.password = "hash-a"
    user.session_version = 1
    assert user.get_session_auth_hash() != before, "session_version 变化后必须失效"


def test_native_login_writes_django_session_keys(monkeypatch):
    """不依赖 auth app / 数据库：验证 backend 与原生 login 的接线。"""
    user = OAUser(id=7, username="u", password="hash-a", session_version=0)
    user.save = lambda *args, **kwargs: None
    monkeypatch.setattr("core.auth_backend._authenticate", lambda username, password: user)

    request = RequestFactory().post("/login/")
    request.session = SessionStore()

    authenticated = authenticate(request, username="u", password="any")
    assert authenticated is user
    login(request, authenticated, backend="core.auth_backend.OAUserBackend")

    assert request.session[SESSION_KEY] == "7"
    assert request.session[BACKEND_SESSION_KEY] == "core.auth_backend.OAUserBackend"
    assert request.session[HASH_SESSION_KEY] == user.get_session_auth_hash()


class _FakeSession(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.flushed = False

    def flush(self):
        self.clear()
        self.flushed = True


class _FakeUserManager:
    def __init__(self, user):
        self.user = user

    def filter(self, **kwargs):
        return self

    def first(self):
        return self.user


def test_load_current_user_accepts_matching_native_hash(monkeypatch):
    user = OAUser(id=7, username="u", password="hash-a", session_version=0)
    monkeypatch.setattr(OAUser, "objects", _FakeUserManager(user))
    session = _FakeSession({
        SESSION_KEY: "7",
        BACKEND_SESSION_KEY: "core.auth_backend.OAUserBackend",
        HASH_SESSION_KEY: user.get_session_auth_hash(),
    })
    assert auth.load_current_user(session) is user


def test_load_current_user_rejects_stale_hash_or_legacy_uid(monkeypatch):
    user = OAUser(id=7, username="u", password="hash-a", session_version=0)
    monkeypatch.setattr(OAUser, "objects", _FakeUserManager(user))

    stale = _FakeSession({
        SESSION_KEY: "7",
        BACKEND_SESSION_KEY: "core.auth_backend.OAUserBackend",
        HASH_SESSION_KEY: "stale",
    })
    assert auth.load_current_user(stale) is None
    assert stale.flushed

    legacy = _FakeSession({"uid": 7})
    assert auth.load_current_user(legacy) is None
    assert legacy.flushed


def test_client_ip_ignores_proxy_headers_unless_trusted():
    from django.test import override_settings
    from core.login_throttle import client_ip

    request = RequestFactory().get(
        "/", REMOTE_ADDR="10.0.0.6",
        HTTP_X_REAL_IP="1.2.3.4", HTTP_X_FORWARDED_FOR="5.6.7.8",
    )
    with override_settings(TRUST_PROXY_HEADERS=False):
        assert client_ip(request) == "10.0.0.6"
    with override_settings(TRUST_PROXY_HEADERS=True):
        assert client_ip(request) == "1.2.3.4"

    no_real = RequestFactory().get(
        "/", REMOTE_ADDR="10.0.0.6", HTTP_X_FORWARDED_FOR="5.6.7.8, 203.0.113.9",
    )
    with override_settings(TRUST_PROXY_HEADERS=True):
        assert client_ip(no_real) == "203.0.113.9"

    bad_header = RequestFactory().get(
        "/", REMOTE_ADDR="10.0.0.6", HTTP_X_REAL_IP="not-an-ip",
        HTTP_X_FORWARDED_FOR="garbage",
    )
    with override_settings(TRUST_PROXY_HEADERS=True):
        assert client_ip(bad_header) == "10.0.0.6"
