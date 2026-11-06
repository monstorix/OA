"""身份组与权限：从 tools/regress.py 的 rbac 组原生化。

覆盖默认矩阵、对象级判定、权限页聚合、页面守门、改组即时生效、用户直接指派与恢复。
默认不执行：
    pytest -m realdata --ds=oa.settings_postgres tests/test_rbac_realdata.py
"""

from __future__ import annotations

from datetime import datetime

import pytest

from core import permissions as perms_cat
from core import rbac
from core.models import Doc, OAUser
from tools.target_user import admin_uid

pytestmark = pytest.mark.realdata


@pytest.fixture
def roles(admin_client):
    by_group: dict[str, OAUser] = {}
    for user in OAUser.objects.order_by("id"):
        by_group.setdefault(rbac.group_key_for(user), user)
    missing = [k for k in ("admin", "editor", "reporter") if k not in by_group]
    if missing:
        pytest.skip("缺少身份组账号：%s" % missing)
    return by_group


@pytest.fixture
def users(roles, client_for_uid):
    return {
        "admin": roles["admin"],
        "editor": roles["editor"],
        "reporter": roles["reporter"],
        "admin_client": client_for_uid(roles["admin"].id),
        "editor_client": client_for_uid(roles["editor"].id),
        "reporter_client": client_for_uid(roles["reporter"].id),
    }


def test_default_matrix(users):
    admin, editor, reporter = users["admin"], users["editor"], users["reporter"]
    a = rbac.permissions_for(admin)
    e = rbac.permissions_for(editor)
    r = rbac.permissions_for(reporter)
    want_a = set(perms_cat.ALL_PERMS)
    want_e = set(perms_cat.ALL_PERMS - perms_cat.EDITOR_ONLY)
    want_r = {"docs.view", "docs.create", "docs.edit.own", "docs.export",
              "search.use", "scores.view"}
    assert not (want_a - a), "管理员缺少权限：%s" % sorted(want_a - a)
    assert not (want_e - e), "编辑缺少默认权限（检查 RBAC 升级）：%s" % sorted(want_e - e)
    assert not (want_r - r), "记者缺少默认权限：%s" % sorted(want_r - r)
    assert e < a and r < e, "权限集应逐级收窄"


def test_object_permission(users):
    reporter = users["reporter"]
    admin = OAUser.objects.get(pk=admin_uid())
    mine = Doc.objects.create(
        DocTitle="__pytest_objperm_mine__", Reporter=reporter.id, type=0,
        status=0, ver=1, DocData=datetime.now(),
    )
    other = Doc.objects.create(
        DocTitle="__pytest_objperm_other__", Reporter=admin.id, type=0,
        status=0, ver=1, DocData=datetime.now(),
    )
    try:
        assert reporter.has_perm("docs.edit.own", mine), "本人稿件应可编辑"
        assert not reporter.has_perm("docs.edit.own", other), "他人稿件不应可编辑"
        assert admin.has_perm("docs.edit.own", other), "管理员应可编辑任意稿件"
        assert reporter.has_perms(["docs.view", "docs.create"]), "has_perms 组合判断失败"
        from core import scope

        assert reporter.has_perm("docs.edit.own", mine) == scope.can_edit(reporter, mine)
    finally:
        Doc.objects.filter(id__in=[mine.id, other.id]).delete()


def test_page_guards(users):
    admin = users["admin_client"]
    assert admin.get("/roles/").status_code == 200
    for suffix in ("?g=admin", "?view=users"):
        assert admin.get("/roles/" + suffix).status_code == 200
    for label in ("editor", "reporter"):
        response = users[label + "_client"].get("/roles/")
        assert response.status_code == 403, "%s 打开 /roles/ 应 403" % label
        assert "无权访问" in response.content.decode("utf-8", "replace")
    assert users["editor_client"].get("/users/").status_code == 403
    assert users["editor_client"].get("/migrate/").status_code == 403


def test_group_grant_and_user_override_restore(users):
    reporter = users["reporter"]
    original = set(rbac.load_config(force=True)["groups"]["reporter"]["perms"])
    original_override = rbac.load_config(force=True)["users"].get(str(reporter.id), "")
    try:
        rbac.save_group("reporter", "记者", original | {"docs.delete"})
        rbac.bust_cache()
        assert rbac.has_perm(reporter, "docs.delete"), "加权限后未生效"

        rbac.set_user_group(reporter.id, "editor")
        rbac.bust_cache()
        assert rbac.has_perm(reporter, "docs.manage") or rbac.has_perm(reporter, "rundown.edit")
        assert rbac.group_key_for(reporter) == "editor"
    finally:
        rbac.save_group("reporter", "记者", original)
        rbac.set_user_group(reporter.id, original_override)
        rbac.bust_cache()

    assert not rbac.has_perm(reporter, "docs.delete"), "清理后记者仍有删除权"
    expected = original_override or "reporter"
    assert rbac.group_key_for(reporter) == expected
