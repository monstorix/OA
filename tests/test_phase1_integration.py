"""阶段一集成测试：原生会话失效与服务端登录限流（需独立 PG 测试库）。"""

from __future__ import annotations

import pytest
from django.db.models import F

from core.auth import hash_password
from core.models import LoginAttempt, OAUser

pytestmark = pytest.mark.integration


@pytest.mark.django_db
def test_session_version_invalidates_existing_session(client_for_uid):
    user = OAUser.objects.create(
        username="phase1_session", password=hash_password("pw-123456")
    )
    client = client_for_uid(user.pk)
    assert client.get("/myinfo/").status_code == 200

    OAUser.objects.filter(pk=user.pk).update(session_version=F("session_version") + 1)
    response = client.get("/myinfo/")
    assert response.status_code == 302
    assert "/login/" in response["Location"]


@pytest.mark.django_db
def test_legacy_password_upgrades_on_login(client):
    """旧 bcrypt_2a / legacy_md5 账号登录成功后自动升级为 PBKDF2。"""
    import hashlib

    from django.contrib.auth.hashers import check_password
    from core.auth import authenticate

    md5_user = OAUser.objects.create(
        username="phase1_md5",
        password="legacy_md5$" + hashlib.md5(b"pw-123456").hexdigest().upper(),
    )
    user = authenticate("phase1_md5", "pw-123456")
    assert user is not None and user.pk == md5_user.pk
    md5_user.refresh_from_db()
    assert md5_user.password.startswith("pbkdf2_sha256$")
    assert check_password("pw-123456", md5_user.password)


@pytest.mark.django_db
def test_login_throttle_is_server_side(client):
    user = OAUser.objects.create(
        username="phase1_lock", password=hash_password("pw-123456")
    )
    for _ in range(5):
        response = client.post(
            "/login/", {"username": "phase1_lock", "password": "wrong"}
        )
        assert response.status_code == 200

    response = client.post(
        "/login/", {"username": "phase1_lock", "password": "pw-123456"}
    )
    assert "尝试次数过多" in response.content.decode("utf-8")
    assert LoginAttempt.objects.count() == 1
    assert OAUser.objects.filter(pk=user.pk).exists()
