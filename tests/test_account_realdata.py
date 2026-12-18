"""找回密码流程：从 tools/regress.py 的 account 组原生化。

覆盖改密分支历史上因局部变量遮蔽导致的 UnboundLocalError。
默认不执行：
    pytest -m realdata --ds=oa.settings_postgres tests/test_account_realdata.py
"""

from __future__ import annotations

import pytest

from core.account_views import answer_hash
from core.auth import verify_password
from core.models import OAUser

pytestmark = pytest.mark.realdata

USERNAME = "__pytest_fp__"


@pytest.fixture
def fp_user(anon_client):
    try:
        user = OAUser.objects.filter(username=USERNAME).first()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("真实库不可用（先用 --ds=oa.settings_postgres）：%s" % exc)
    if user is None:
        user = OAUser.objects.create(
            username=USERNAME,
            password="!",
            security_question="回归密保问题?",
            security_answer=answer_hash("回归答案"),
        )
    try:
        yield user
    finally:
        OAUser.objects.filter(username=USERNAME).delete()


def test_password_recovery(anon_client, fp_user):
    anon_client.post("/findpass/", {"step": "1", "name": USERNAME})

    response = anon_client.post(
        "/findpass/", {"step": "2", "ans": "错误答案", "np1": "", "np2": ""}
    )
    assert "还可尝试" in response.content.decode("utf-8", "replace")

    # 答对但新口令不合法：应提示校验错误，而不是 500
    response = anon_client.post(
        "/findpass/", {"step": "2", "ans": "回归答案", "np1": "123", "np2": "123"}
    )
    html = response.content.decode("utf-8", "replace")
    assert response.status_code == 200
    assert "新密码必须" in html

    response = anon_client.post(
        "/findpass/",
        {"step": "2", "ans": "回归答案", "np1": "regress-密码1", "np2": "regress-密码1"},
    )
    html = response.content.decode("utf-8", "replace")
    assert "密码已重置" in html
    fp_user.refresh_from_db()
    assert verify_password("regress-密码1", fp_user.password)
