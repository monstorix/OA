"""阶段一集成测试：原生会话失效与服务端登录限流（需独立 PG 测试库）。"""

from __future__ import annotations

import pytest
from django.db.models import F
from django.test import override_settings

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
def test_logout_requires_post(client_for_uid):
    user = OAUser.objects.create(
        username="phase1_logout", password=hash_password("pw-123456")
    )
    client = client_for_uid(user.pk)
    assert client.get("/myinfo/").status_code == 200
    # GET 登出不产生副作用，避免被第三方页面强制踢下线。
    client.get("/logout/")
    assert client.get("/myinfo/").status_code == 200
    assert client.post("/logout/").status_code == 302
    assert client.get("/myinfo/").status_code == 302


@pytest.mark.django_db
def test_security_response_headers(client):
    response = client.get("/login/")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert response["X-Frame-Options"] == "SAMEORIGIN"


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
    assert LoginAttempt.objects.count() == 3
    assert OAUser.objects.filter(pk=user.pk).exists()


@pytest.mark.django_db
def test_login_throttle_username_dimension_across_ips(client):
    """同一用户名换 IP 连续失败仍应锁定，不能靠换 IP 绕过。"""
    OAUser.objects.create(
        username="phase1_user_lock", password=hash_password("pw-123456")
    )
    for index in range(5):
        client.post(
            "/login/", {"username": "phase1_user_lock", "password": "wrong"},
            REMOTE_ADDR="10.1.0.%d" % (index + 1),
        )
    response = client.post(
        "/login/", {"username": "phase1_user_lock", "password": "pw-123456"},
        REMOTE_ADDR="10.1.0.99",
    )
    assert "尝试次数过多" in response.content.decode("utf-8")


@pytest.mark.django_db
@override_settings(LOGIN_IP_MAX_FAILS=2)
def test_login_throttle_ip_dimension_across_usernames(client):
    """同一 IP 连续失败多个用户名后，新用户名也应被暂时拒绝。"""
    for index in range(2):
        client.post(
            "/login/", {"username": "phase1_ip_%d" % index, "password": "wrong"},
            REMOTE_ADDR="10.2.0.5",
        )
    response = client.post(
        "/login/", {"username": "phase1_ip_new", "password": "wrong"},
        REMOTE_ADDR="10.2.0.5",
    )
    assert "尝试次数过多" in response.content.decode("utf-8")


@pytest.mark.django_db
@override_settings(REGISTER_MAX_ATTEMPTS=2)
def test_register_throttle_by_ip(client):
    for _ in range(2):
        response = client.post("/register/", {"name": ""}, REMOTE_ADDR="10.3.0.5")
        assert response.status_code == 200
    blocked = client.post("/register/", {"name": ""}, REMOTE_ADDR="10.3.0.5")
    assert "注册操作过于频繁" in blocked.content.decode("utf-8")


@pytest.mark.django_db
def test_findpass_throttle_survives_restart_and_new_client():
    """密保答错计数落库：重启流程、清 Cookie 后仍被锁。"""
    from django.test import Client

    from core.account_views import answer_hash

    OAUser.objects.create(
        username="phase1_fp_lock",
        password=hash_password("pw-123456"),
        security_question="测试密保问题?",
        security_answer=answer_hash("正确答案"),
    )
    for _ in range(5):
        client = Client(HTTP_HOST="localhost")
        client.post("/findpass/", {"step": "1", "name": "phase1_fp_lock"})
        wrong = client.post(
            "/findpass/", {"step": "2", "ans": "错误答案", "np1": "", "np2": ""}
        )
        assert wrong.status_code == 200

    fresh = Client(HTTP_HOST="localhost")
    fresh.get("/findpass/?restart=1")
    fresh.post("/findpass/", {"step": "1", "name": "phase1_fp_lock"})
    locked = fresh.post(
        "/findpass/",
        {"step": "2", "ans": "正确答案", "np1": "new-12345678", "np2": "new-12345678"},
    )
    html = locked.content.decode("utf-8")
    assert "尝试次数过多" in html
    assert "密码已重置" not in html
