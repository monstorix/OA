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


def test_hash_password_uses_legacy_2a_prefix():
    stored = auth.hash_password("secret-pass")
    assert stored.startswith("$2a$")
    assert len(stored) == 60


def test_verify_bcrypt_roundtrip():
    stored = auth.hash_password("secret-pass")
    assert auth.verify_password("secret-pass", stored) is True
    assert auth.verify_password("wrong-pass", stored) is False


def test_verify_legacy_md5_is_case_insensitive():
    stored = hashlib.md5(b"secret-pass").hexdigest()
    assert auth.verify_password("secret-pass", stored) is True
    assert auth.verify_password("secret-pass", stored.upper()) is True
    assert auth.verify_password("wrong-pass", stored) is False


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
