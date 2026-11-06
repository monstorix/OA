"""auth 组迁入（真实库部分）：MD5 惰性升级与连续失败限速。"""

from __future__ import annotations

import hashlib

import pytest
from django.conf import settings
from django.test import Client

from core.auth import hash_password
from core.models import OAUser

pytestmark = pytest.mark.realdata


@pytest.fixture(autouse=True)
def _fast_bcrypt(monkeypatch):
    monkeypatch.setattr(settings, "PASSWORD_BCRYPT_ROUNDS", 4)


def test_md5_lazy_upgrade_to_bcrypt(admin_client):
    legacy = OAUser.objects.create(
        username="__pytest_md5__",
        password=hashlib.md5(b"legacy-pass-1").hexdigest().upper(),
    )
    try:
        # 必须用未登录的 Client：admin_client 自带会话会直接跳转
        resp = Client(HTTP_HOST="localhost").post(
            "/login/", {"username": "__pytest_md5__", "password": "legacy-pass-1"})
        assert resp.status_code == 302, "MD5 账号登录失败"
        legacy.refresh_from_db()
        assert legacy.password.startswith("$2"), "登录后未升级为 bcrypt"
        again = Client(HTTP_HOST="localhost").post(
            "/login/", {"username": "__pytest_md5__", "password": "legacy-pass-1"})
        assert again.status_code == 302, "升级后无法登录"
    finally:
        legacy.delete()


def test_login_throttle_after_repeated_failures(admin_client):
    user = OAUser.objects.create(
        username="__pytest_thr__", password=hash_password("right-pass-1")
    )
    try:
        client = Client(HTTP_HOST="localhost")
        for _ in range(5):
            client.post("/login/", {"username": "__pytest_thr__", "password": "wrong-pass"})
        resp = client.post("/login/", {"username": "__pytest_thr__", "password": "right-pass-1"})
        html = resp.content.decode("utf-8", "replace")
        assert resp.status_code == 200, "锁定期间仍登录成功"
        assert "尝试次数过多" in html, "未提示锁定"
    finally:
        user.delete()
