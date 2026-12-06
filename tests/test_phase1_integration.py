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
