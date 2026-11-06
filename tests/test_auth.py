"""口令哈希与校验（纯逻辑，不连库）。"""

from __future__ import annotations

import hashlib

import pytest
from django.conf import settings

from core import auth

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
