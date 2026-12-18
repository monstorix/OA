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
def test_account_forms_register_findpass_and_myinfo():
    from django.test import Client

    from core.auth import verify_password

    client = Client(HTTP_HOST="localhost")
    res = client.post("/register/", {
        "name": "phase1_form_reg",
        "pass": "reg-12345678",
        "pass2": "reg-12345678",
        "sq_q": "您母亲的名字是什么？",
        "sq_a": "张三",
    })
    assert res.status_code == 200
    assert "注册成功" in res.content.decode("utf-8")
    user = OAUser.objects.get(username="phase1_form_reg")
    assert verify_password("reg-12345678", user.password)

    dup = client.post("/register/", {
        "name": "phase1_form_reg", "pass": "reg-12345678", "pass2": "reg-12345678",
    })
    assert "该用户名已存在" in dup.content.decode("utf-8")

    start = client.post("/findpass/", {"step": "1", "name": "phase1_form_reg"})
    assert start.status_code == 200
    wrong = client.post("/findpass/", {
        "step": "2", "ans": "错误", "np1": "", "np2": "",
    })
    assert "还可尝试" in wrong.content.decode("utf-8")
    reset = client.post("/findpass/", {
        "step": "2", "ans": "张三", "np1": "new-12345678", "np2": "new-12345678",
    })
    assert "密码已重置" in reset.content.decode("utf-8")
    user.refresh_from_db()
    assert verify_password("new-12345678", user.password)

    assert client.post("/login/", {
        "username": "phase1_form_reg", "password": "new-12345678",
    }).status_code == 302
    profile = client.post("/myinfo/", {
        "action": "profile", "user_name": "phase1_form_reg2",
        "old_pass": "new-12345678", "new_pass": "", "new_pass2": "",
    })
    assert profile.status_code == 200
    assert "保存成功" in profile.content.decode("utf-8")
    user.refresh_from_db()
    assert user.username == "phase1_form_reg2"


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
