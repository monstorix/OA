"""common 组迁入：需要库里数据才能验证的表单校验与分页入口。

纯逻辑部分已收敛在 `tests/test_common.py`（默认套件即覆盖）；这里只保留
依赖真实库账号/页面渲染的两项：

    pytest -m realdata --ds=oa.settings_postgres tests/test_common_realdata.py
"""

from __future__ import annotations

import pytest

from tests.support import fetch_ok

pytestmark = pytest.mark.realdata


def test_user_create_form_matches_migration_contract(admin_client):
    """用户新建表单：空值/重名/弱口令/不一致/非法组/合法输入的文案不变。"""
    from core import rbac
    from core.forms import UserCreateForm
    from core.models import OAUser

    groups = [{"key": row["key"]} for row in rbac.group_list()]

    def err(**kwargs):
        data = {
            "username": "__ft__", "password": "Abcdef12",
            "password2": "Abcdef12", "group": "reporter",
        }
        data.update(kwargs)
        form = UserCreateForm(data, groups=groups)
        return form.is_valid(), form.first_error

    existing = (
        OAUser.objects.exclude(username="").values_list("username", flat=True).first()
        or "admin"
    )
    assert err(username="  ")[1] == "用户名不能为空"
    assert err(username=existing)[1] == "该用户名已存在，请换一个"
    assert err(password="", password2="")[1] == "密码必须为 8-64 位"
    assert err(password="abc", password2="abc")[1] == "密码必须为 8-64 位"
    assert err(password2="Abcdef13")[1] == "两次输入的密码不一致"
    assert err(group="nope")[1] == "身份组无效或当前账号无权授予该身份组"
    ok, message = err(username="__ft_ok__")
    assert ok and message == "", "合法输入被误拒：%s" % message


@pytest.mark.parametrize(
    "path",
    [
        "/docs/?iPageNum=999",
        "/tags/?page=999",
        "/users/?page=999",
        "/search/?kw=a&iPageNum=999",
        "/rundown/?page=999",
    ],
)
def test_out_of_range_page_number_does_not_500(admin_client, path):
    fetch_ok(admin_client, path)
