"""Django 原生多组并集集成测试（独立 PG 测试库）。

覆盖：
- 用户多身份组的权限并集、标签、对象级编辑、可见范围共享组；
- 审核阶段绑定任一组命中；
- 账号管理/权限设置的多组写入、多选界面与自我锁定保护。

    pytest -m integration tests/test_rbac_multigroup_integration.py
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from urllib.parse import urlencode

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from core import permissions as perms_cat, rbac, review as review_service, scope as doc_scope
from core.auth import populate_session
from core.models import Doc, OAUser

pytestmark = pytest.mark.integration


def _client(user: OAUser) -> Client:
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=user.id))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _make_group(key: str, label: str, perms: set[str]) -> None:
    rbac.save_group(key, label, perms)


def _admin(db) -> OAUser:
    admin = OAUser.objects.create(username="__mg_admin__")
    rbac.set_user_group(admin.id, "admin")
    return admin


def test_permissions_union_labels_and_ungrouped(db):
    _make_group("mg_base", "基线组", {"docs.view", "docs.create"})
    _make_group("mg_extra", "增强组", {"docs.edit.own", "scores.view"})
    user = OAUser.objects.create(username="__mg_union__")
    rbac.set_user_groups(user.id, ["mg_base", "mg_extra"])
    rbac.bust_cache()

    assert rbac.assigned_group_keys(user.id) == ("mg_base", "mg_extra")
    assert rbac.group_keys_for(user) == ("mg_base", "mg_extra")
    perms = rbac.permissions_for(user)
    assert {"docs.view", "docs.create", "docs.edit.own", "scores.view"} <= perms
    assert "docs.delete" not in perms
    assert rbac.has_perm(user, "docs.create")
    assert rbac.has_perm(user, "scores.view")
    labels = rbac.group_labels_for(user)
    assert labels == ("基线组", "增强组")
    assert user.group_label == "基线组、增强组"
    assert user.group_labels == ("基线组", "增强组")

    # 减少组后权限收缩；清空显式组不再隐式回退 reporter
    rbac.set_user_groups(user.id, ["mg_extra"])
    rbac.bust_cache()
    assert rbac.has_perm(user, "scores.view")
    assert not rbac.has_perm(user, "docs.create")
    rbac.set_user_groups(user.id, [])
    rbac.bust_cache()
    assert rbac.group_keys_for(user) == ()
    assert rbac.permissions_for(user) == frozenset()
    assert rbac.label_for(user) == "未分组"
    assert not rbac.has_perm(user, "docs.view")


def test_object_permission_and_scope_shared_group(db):
    _make_group("mg_view", "范围组", {"docs.view", "search.scope.group"})
    _make_group("mg_edit", "编辑组", {"docs.edit.own"})
    _make_group("mg_other", "其他组", {"scores.view"})
    a = OAUser.objects.create(username="__mg_scope_a__")
    b = OAUser.objects.create(username="__mg_scope_b__")
    c = OAUser.objects.create(username="__mg_scope_c__")
    rbac.set_user_groups(a.id, ["mg_view", "mg_edit"])
    rbac.set_user_groups(b.id, ["mg_view", "mg_other"])
    rbac.set_user_groups(c.id, ["mg_other"])
    rbac.bust_cache()

    doc_a = Doc.objects.create(
        title="A 的稿件", reporter=a, platform_id="standard",
        status=0, ver=1, submitted_at=datetime.now(),
    )
    doc_b = Doc.objects.create(
        title="B 的稿件", reporter=b, platform_id="standard",
        status=0, ver=1, submitted_at=datetime.now(),
    )
    doc_c = Doc.objects.create(
        title="C 的稿件", reporter=c, platform_id="standard",
        status=0, ver=1, submitted_at=datetime.now(),
    )

    assert doc_scope.scope_of(a) == doc_scope.SCOPE_GROUP
    assert doc_scope.can_edit(a, doc_a) is True  # 并集里的 docs.edit.own 生效
    assert doc_scope.can_edit(a, doc_b) is False
    assert doc_scope.can_see(a, doc_b) is True   # 与 B 共享 mg_view
    assert doc_scope.can_see(a, doc_a) is True
    assert doc_scope.can_see(a, doc_c) is False  # 与 C 无共享组


def test_review_stage_eligible_with_any_group(db):
    _make_group("mg_reviewer", "审稿组", {"docs.review"})
    user = OAUser.objects.create(username="__mg_reviewer__")
    rbac.set_user_groups(user.id, ["reporter", "mg_reviewer"])
    rbac.bust_cache()
    stage = review_service.StageSpec(
        id=1, flow_id=1, key="review", name="审稿", sortno=1,
        groups=frozenset({"mg_reviewer"}),
    )
    plain = OAUser.objects.create(username="__mg_plain__")
    rbac.set_user_group(plain.id, "reporter")
    rbac.bust_cache()
    assert review_service.stage_eligible(user, stage) is True
    assert review_service.stage_eligible(plain, stage) is False
    assert review_service.stage_eligible(user, review_service.StageSpec(
        id=1, flow_id=1, key="open", name="开放", sortno=1, groups=frozenset(),
    )) is True


def test_can_manage_account_uses_union_permissions(db):
    _make_group("mg_acct_mgr", "账号权限", {"users.manage"})
    _make_group("mg_acct_base", "账号基线", {
        "docs.view", "docs.create", "docs.edit.own", "docs.export",
        "search.use", "scores.view",
        "search.scope.group", "search.scope.all",
    })
    actor = OAUser.objects.create(username="__mg_actor__")
    rbac.set_user_groups(actor.id, ["mg_acct_mgr", "mg_acct_base"])
    target = OAUser.objects.create(username="__mg_target__")
    rbac.set_user_group(target.id, "reporter")
    admin = _admin(db)
    rbac.bust_cache()
    assert rbac.can_manage_account(actor, target) is True
    assert rbac.can_manage_account(actor, admin) is False
    assert rbac.can_manage_account(admin, target) is True


def test_role_manager_lockout_with_multiple_groups(db):
    _make_group("mg_ra", "权限甲", {"roles.manage", "users.manage"})
    _make_group("mg_rb", "权限乙", {"roles.manage", "users.manage"})
    actor = OAUser.objects.create(username="__mg_role_actor__")
    rbac.set_user_groups(actor.id, ["mg_ra", "mg_rb"])
    client = _client(actor)

    # 组甲移除 roles.manage：组乙仍保留，允许
    first = client.post(reverse("roles_page"), {
        "action": "save_group", "key": "mg_ra", "label": "权限甲",
        "perm": ["users.manage"],
    })
    assert first.status_code == 302
    assert "roles.manage" not in rbac.group_spec("mg_ra", force=True)["perms"]

    # 组乙也移除 roles.manage：操作者将失去权限设置，拒绝
    second = client.post(reverse("roles_page"), {
        "action": "save_group", "key": "mg_rb", "label": "权限乙",
        "perm": ["users.manage"],
    })
    assert second.status_code == 200
    assert "不能移除当前账号的「权限设置」权限" in second.content.decode("utf-8")
    assert "roles.manage" in rbac.group_spec("mg_rb", force=True)["perms"]


def test_user_pages_multi_group_ui_and_writes(db):
    admin = _admin(db)
    client = _client(admin)
    _make_group("mg_ui_extra", "栏目协作", {"scores.view"})
    target = OAUser.objects.create(username="__mg_ui_target__")
    rbac.set_user_groups(target.id, ["reporter", "mg_ui_extra"])
    rbac.bust_cache()

    list_html = client.get(reverse("user_list")).content.decode("utf-8")
    assert "__mg_ui_target__" in list_html
    assert "记者" in list_html and "栏目协作" in list_html

    edit_html = client.get(reverse("user_edit", args=[target.id])).content.decode("utf-8")
    assert "u-group-reporter" in edit_html
    assert "u-group-mg_ui_extra" in edit_html
    assert re.search(
        r'id="u-group-mg_ui_extra"[^>]*checked', edit_html, re.S
    )

    # 编辑页多组提交保存
    body = urlencode({
        "username": target.username,
        "groups": ["reporter", "mg_ui_extra"],
        "password": "", "password2": "",
    }, doseq=True)
    saved = client.post(
        reverse("user_edit", args=[target.id]), data=body,
        content_type="application/x-www-form-urlencoded",
    )
    assert saved.status_code == 302 and "msg=saved" in saved["Location"]
    target.refresh_from_db()
    assert set(rbac.group_keys_for(target)) == {"reporter", "mg_ui_extra"}

    # 批量新增：同一批账号可指定多个初始身份组（同时兼容旧 group 单值）
    body = urlencode({
        "action": "create_users",
        "usernames": "__mg_batch__",
        "groups": ["reporter", "mg_ui_extra"],
        "password": "BatchPass#2026",
        "password2": "BatchPass#2026",
    }, doseq=True)
    created = client.post(
        reverse("user_list"), data=body,
        content_type="application/x-www-form-urlencoded",
    )
    assert created.status_code == 302
    new_user = OAUser.objects.get(username="__mg_batch__")
    assert set(rbac.group_keys_for(new_user)) == {"reporter", "mg_ui_extra"}

    # 新建页多组提交
    body = urlencode({
        "username": "__mg_new__",
        "groups": ["mg_ui_extra", "mg_view_fake_not_used"],
        "password": "BatchPass#2026",
        "password2": "BatchPass#2026",
    }, doseq=True)
    bad = client.post(
        reverse("user_new"), data=body,
        content_type="application/x-www-form-urlencoded",
    )
    assert bad.status_code == 200
    assert not OAUser.objects.filter(username="__mg_new__").exists()


def test_roles_user_dialog_multi_group_assignment(db):
    admin = _admin(db)
    client = _client(admin)
    _make_group("mg_dialog_extra", "值班编辑", {"docs.review"})
    target = OAUser.objects.create(username="__mg_dialog_target__")
    rbac.set_user_group(target.id, "reporter")
    rbac.bust_cache()

    page_html = client.get(reverse("roles_page") + "?view=users").content.decode("utf-8")
    assert 'id="assignUser%d"' % target.id in page_html
    assert 'name="user:%d"' % target.id in page_html
    assert 'id="rolesBulkForm"' in page_html
    assert 'roles-user-cb' in page_html

    # 多选提交
    body = urlencode({
        "action": "save_users",
        "single": "1",
        "user:%d" % target.id: ["reporter", "mg_dialog_extra"],
    }, doseq=True)
    saved = client.post(
        reverse("roles_page"), data=body,
        content_type="application/x-www-form-urlencoded",
    )
    assert saved.status_code == 302 and "msg=user" in saved["Location"]
    assert set(rbac.group_keys_for(OAUser.objects.get(pk=target.id))) == {
        "reporter", "mg_dialog_extra",
    }

    # 全部取消勾选：单用户弹窗提交必须报错且不改动
    body = urlencode({"action": "save_users", "single": "1"})
    empty = client.post(
        reverse("roles_page"), data=body,
        content_type="application/x-www-form-urlencoded",
    )
    assert empty.status_code == 200
    assert "请至少选择一个身份组" in empty.content.decode("utf-8")
    assert set(rbac.group_keys_for(OAUser.objects.get(pk=target.id))) == {
        "reporter", "mg_dialog_extra",
    }

    # 批量指派：多账号统一设为同一组组合
    second = OAUser.objects.create(username="__mg_dialog_second__")
    rbac.set_user_group(second.id, "reporter")
    rbac.bust_cache()
    body = urlencode({
        "action": "save_users_bulk",
        "ids": [str(target.id), str(second.id)],
        "groups": ["reporter", "mg_dialog_extra"],
        "next": "/roles/?view=users",
    }, doseq=True)
    bulk = client.post(
        reverse("roles_page"), data=body,
        content_type="application/x-www-form-urlencoded",
    )
    assert bulk.status_code == 302 and "msg=user" in bulk["Location"]
    for uid in (target.id, second.id):
        assert set(rbac.group_keys_for(OAUser.objects.get(pk=uid))) == {
            "reporter", "mg_dialog_extra",
        }

    # 未勾选账号
    no_pick = client.post(reverse("roles_page"), {
        "action": "save_users_bulk", "groups": ["reporter"],
    })
    assert no_pick.status_code == 200
    assert "请先勾选要调整的账号" in no_pick.content.decode("utf-8")

    # 批量把当前账号降级为无 roles.manage 的组 → 拒绝
    body = urlencode({
        "action": "save_users_bulk",
        "ids": [str(admin.id)],
        "groups": ["reporter"],
    }, doseq=True)
    self_demote = client.post(
        reverse("roles_page"), data=body,
        content_type="application/x-www-form-urlencoded",
    )
    assert self_demote.status_code == 200
    assert "不能把自己的账号改成没有「权限设置」权限的组" in self_demote.content.decode("utf-8")
    assert rbac.group_has_perm(rbac.group_key_for(OAUser.objects.get(pk=admin.id)), "roles.manage")


def test_permission_ui_controls_and_select_save(db):
    admin = _admin(db)
    client = _client(admin)
    _make_group("mg_ui_perm", "界面测试组", {"docs.view"})
    page = client.get(reverse("roles_page") + "?g=mg_ui_perm").content.decode("utf-8")
    assert 'name="choice_docs_edit"' in page
    assert 'name="choice_docs_recycle"' in page
    assert 'name="choice_search_scope"' in page
    assert 'role="switch"' in page
    assert "nav-pills-vertical" in page
    assert 'class="tab-content"' in page
    for key in ("docs", "search_scores", "forms", "resources", "system"):
        assert 'id="permTab-%s"' % key in page
        assert 'id="permPane-%s"' % key in page

    # 浏览器提交：开关走 perm 列表，分级权限走下拉字段
    saved = client.post(reverse("roles_page"), {
        "action": "save_group",
        "key": "mg_ui_perm",
        "label": "界面测试组",
        "perm": ["docs.view", "docs.create"],
        "choice_docs_edit": "any",
        "choice_docs_recycle": "view",
        "choice_search_scope": "all",
        "choice_scores": "edit",
        "choice_rundown": "edit",
    })
    assert saved.status_code == 302 and "msg=saved" in saved["Location"]
    perms = rbac.group_spec("mg_ui_perm", force=True)["perms"]
    assert {
        "docs.view", "docs.create",
        "docs.edit.own", "docs.edit.any",
        "docs.recycle.view",
        "search.scope.group", "search.scope.all",
        "scores.view", "scores.edit",
        "rundown.use", "rundown.edit",
    } <= perms


def test_usergroup_audit_backfills_reporter_explicitly(db):
    _make_group("mg_keep", "保留组", {"docs.view"})
    user = OAUser.objects.create(username="__mg_zero__")
    rbac.bust_cache()
    assert rbac.group_keys_for(user) == ()
    assert not rbac.has_perm(user, "docs.view")

    out = io.StringIO()
    call_command("usergroup_audit", stdout=out)
    assert "未分组 1" in out.getvalue()
    assert rbac.group_keys_for(user) == ()  # 默认 dry-run 不写库

    out = io.StringIO()
    call_command("usergroup_audit", "--commit", stdout=out)
    rbac.bust_cache()
    assert rbac.group_keys_for(OAUser.objects.get(pk=user.id)) == ("reporter",)
    assert rbac.has_perm(OAUser.objects.get(pk=user.id), "docs.view")
