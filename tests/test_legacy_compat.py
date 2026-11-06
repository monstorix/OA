"""legacy 组迁入：旧库遗留列（urole/sflk）已随 MariaDB 退役。

模型侧契约不需要连库（默认套件即覆盖）；页面侧需要真实库管理员会话。
"""

from __future__ import annotations

import pytest

from tests.support import fetch_ok


@pytest.mark.unit
def test_model_no_longer_maps_legacy_columns():
    from core.models import OAUser

    names = {field.name for field in OAUser._meta.fields}
    assert "urole" not in names and "sflk" not in names, "模型仍在映射遗留列：%s" % names


@pytest.mark.realdata
def test_roles_page_has_no_legacy_role_mapping(admin_client):
    html = fetch_ok(admin_client, "/roles/")
    assert "view=urole" not in html, "权限设置页仍有旧角色映射入口"
    assert "旧角色映射" not in html, "权限设置页仍有旧角色文案"
