"""账号管理批量功能集成测试（独立 PG 测试库）。

覆盖：
- 批量新增：整批原子创建、重名/非法用户名整批拒绝并保留重开；
- 批量归档/还原：稿件 pool/pool_at 变更、台账记录与权限守卫；
- 批量删除：与自己/稿件关联/最后权限管理员的守卫，部分成功与明细；
- 列表页批量控件与权限显隐。

    pytest -m integration tests/test_user_bulk_integration.py
"""

from __future__ import annotations

from datetime import datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import permissions as perms_cat
from core import rbac
from core.auth import populate_session
from core.models import (
    Doc,
    DocEditLock,
    DocEditTabLock,
    DocPoolLog,
    DocReporter,
    OAUser,
)

pytestmark = pytest.mark.integration


def _client(user: OAUser, group: str | None = None) -> Client:
    if group:
        rbac.set_user_group(user.id, group)
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=user.id))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _admin_client(db) -> tuple[OAUser, Client]:
    admin = OAUser.objects.create(username="__bulk_admin__")
    return admin, _client(admin, "admin")


def _doc(reporter: OAUser, title: str, *, pool: int = 0) -> Doc:
    return Doc.objects.create(
        title=title,
        reporter=reporter,
        platform_id="standard",
        status=0,
        ver=1,
        pool=pool,
        submitted_at=datetime.now(),
    )


def test_batch_create_users_success(db):
    _admin, client = _admin_client(db)
    response = client.post(reverse("user_list"), {
        "action": "create_users",
        "usernames": "__batch_a__\n__batch_b__, __batch_c__",
        "group": "reporter",
        "password": "BatchPass#2026",
        "password2": "BatchPass#2026",
    })
    assert response.status_code == 302
    assert "msg=batch_created" in response["Location"]
    assert "n=3" in response["Location"]

    created = list(OAUser.objects.filter(
        username__in=["__batch_a__", "__batch_b__", "__batch_c__"]
    ).order_by("username"))
    assert len(created) == 3
    for user in created:
        assert user.check_password("BatchPass#2026")
        assert rbac.group_key_for(user) == "reporter"

    page = client.get(response["Location"]).content.decode("utf-8")
    assert "已创建 3 个账号。" in page


def test_batch_create_rejects_existing_without_partial_write(db):
    _admin, client = _admin_client(db)
    existing = OAUser.objects.create(username="__batch_exist__")
    response = client.post(reverse("user_list"), {
        "action": "create_users",
        "usernames": "__batch_new_ok__\n__batch_exist__",
        "group": "editor",
        "password": "BatchPass#2026",
        "password2": "BatchPass#2026",
    })
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "该用户名已存在" in html
    assert "data-auto-open" in html
    assert not OAUser.objects.filter(username="__batch_new_ok__").exists()
    assert OAUser.objects.filter(pk=existing.id).exists()


def test_batch_create_rejects_invalid_and_duplicate_names(db):
    _admin, client = _admin_client(db)
    response = client.post(reverse("user_list"), {
        "action": "create_users",
        "usernames": "__batch_dup__\n__BATCH_DUP__\n" + "x" * 25,
        "group": "reporter",
        "password": "BatchPass#2026",
        "password2": "BatchPass#2026",
    })
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "重复" in html
    assert "用户名不能超过 20 字" in html
    assert not OAUser.objects.filter(username__in=["__batch_dup__", "__BATCH_DUP__"]).exists()


def test_batch_create_requires_users_manage(db):
    viewer = OAUser.objects.create(username="__bulk_viewer__")
    rbac.save_group("bulk_viewer", "只读", {"docs.view"})
    client = _client(viewer, "bulk_viewer")
    assert client.get(reverse("user_list")).status_code == 403
    response = client.post(reverse("user_list"), {
        "action": "create_users",
        "usernames": "__nope__",
        "group": "reporter",
        "password": "BatchPass#2026",
        "password2": "BatchPass#2026",
    })
    assert response.status_code == 403
    assert not OAUser.objects.filter(username="__nope__").exists()


def test_bulk_archive_restore_updates_pool_and_logs(db):
    _admin, client = _admin_client(db)
    target = OAUser.objects.create(username="__bulk_reporter_a__")
    rbac.set_user_group(target.id, "reporter")
    empty = OAUser.objects.create(username="__bulk_reporter_b__")
    rbac.set_user_group(empty.id, "reporter")

    hot = _doc(target, "热区稿")
    cold = _doc(target, "冷备稿", pool=1)
    deleted = _doc(target, "已删除稿")
    deleted.deleted_at = datetime.now()
    deleted.save(update_fields=["deleted_at"])

    response = client.post(reverse("user_bulk"), {
        "action": "archive",
        "ids": [str(target.id), str(empty.id)],
    })
    assert response.status_code == 302
    assert "msg=bulk" in response["Location"]

    hot.refresh_from_db()
    cold.refresh_from_db()
    deleted.refresh_from_db()
    assert hot.pool == 1 and hot.pool_at is not None
    assert cold.pool == 1
    assert deleted.pool == 0  # 已删除稿件不参与归档

    log = DocPoolLog.objects.filter(action="archive", mode="reporter").latest("id")
    assert log.doc_count == 1
    assert log.reporter_ids == str(target.id)
    assert log.user_id == _admin.id
    assert "账号管理批量归档" in log.cond_text

    page = client.get(response["Location"]).content.decode("utf-8")
    assert "已为 1 个账号归档 1 篇稿件。" in page
    assert "跳过 1 个无待处理稿件的账号。" in page
    # 结果提示是一次性的，刷新后不再重复出现
    again = client.get(reverse("user_list")).content.decode("utf-8")
    assert "已为 1 个账号归档 1 篇稿件。" not in again

    restored = client.post(reverse("user_bulk"), {
        "action": "restore",
        "ids": [str(target.id)],
    })
    assert restored.status_code == 302
    hot.refresh_from_db()
    cold.refresh_from_db()
    assert hot.pool == 0 and hot.pool_at is None
    assert cold.pool == 0 and cold.pool_at is None
    restore_log = DocPoolLog.objects.filter(action="restore", mode="reporter").latest("id")
    assert restore_log.doc_count == 2
    assert restore_log.reporter_ids == str(target.id)


def test_bulk_archive_requires_archive_permission(db):
    operator = OAUser.objects.create(username="__bulk_user_admin__")
    rbac.save_group("bulk_user_admin", "账号管理员", {"users.manage"})
    client = _client(operator, "bulk_user_admin")
    target = OAUser.objects.create(username="__bulk_arch_tgt__")
    doc = _doc(target, "受保护稿件")

    response = client.post(reverse("user_bulk"), {
        "action": "archive",
        "ids": [str(target.id)],
    })
    assert response.status_code == 403
    doc.refresh_from_db()
    assert doc.pool == 0
    assert not DocPoolLog.objects.filter(action="archive", mode="reporter").exists()


def test_bulk_archive_skips_higher_privileged_account(db):
    """拥有 users.manage 但权限低于目标的账号，不能通过批量归档改对方稿件。"""
    operator = OAUser.objects.create(username="__bulk_archive_op__")
    rbac.save_group("bulk_archive_op", "账号与归档", {"users.manage", "docs.archive.manage"})
    client = _client(operator, "bulk_archive_op")
    target = OAUser.objects.create(username="__bulk_root__")
    rbac.set_user_group(target.id, "admin")
    doc = _doc(target, "高权限稿件")

    response = client.post(reverse("user_bulk"), {
        "action": "archive",
        "ids": [str(target.id)],
    })
    assert response.status_code == 302
    doc.refresh_from_db()
    assert doc.pool == 0
    page = client.get(response["Location"]).content.decode("utf-8")
    assert "权限高于当前账号" in page


def test_bulk_delete_skips_self_in_use_and_protected(db):
    admin, client = _admin_client(db)
    plain = OAUser.objects.create(username="__bulk_plain__")
    doc_owner = OAUser.objects.create(username="__bulk_owner__")
    bind_only = OAUser.objects.create(username="__bulk_bind__")
    _doc(doc_owner, "关联稿件")
    doc = _doc(admin, "参与稿件")
    DocReporter.objects.create(doc=doc, user=bind_only)
    DocEditLock.objects.create(
        doc=doc, user=plain, user_name=plain.username, hb_time=datetime.now()
    )
    DocEditTabLock.objects.create(
        doc=doc, user=plain, tab_key="main", user_name=plain.username,
        hb_time=datetime.now(),
    )

    response = client.post(reverse("user_bulk"), {
        "action": "delete_users",
        "ids": [str(admin.id), str(plain.id), str(doc_owner.id), str(bind_only.id)],
    })
    assert response.status_code == 302
    assert "msg=bulk" in response["Location"]

    assert OAUser.objects.filter(pk=admin.id).exists()
    assert OAUser.objects.filter(pk=doc_owner.id).exists()
    assert OAUser.objects.filter(pk=bind_only.id).exists()
    assert not OAUser.objects.filter(pk=plain.id).exists()
    assert not DocEditLock.objects.filter(user_id=plain.id).exists()
    assert not DocEditTabLock.objects.filter(user_id=plain.id).exists()

    page = client.get(response["Location"]).content.decode("utf-8")
    assert "已删除 1 个账号。" in page
    assert "跳过 3 个账号。" in page
    assert "当前登录账号不能删除" in page
    assert "仍关联稿件" in page


def test_bulk_delete_skips_higher_privileged_account(db):
    operator = OAUser.objects.create(username="__bulk_operator__")
    rbac.save_group("bulk_operator", "账号管理员", {"users.manage"})
    victim = OAUser.objects.create(username="__bulk_role_admin__")
    rbac.save_group("bulk_role_admin", "权限管理员", {"roles.manage", "users.manage"})
    rbac.set_user_group(victim.id, "bulk_role_admin")
    client = _client(operator, "bulk_operator")

    response = client.post(reverse("user_bulk"), {
        "action": "delete_users",
        "ids": [str(victim.id)],
    })
    assert response.status_code == 302
    assert OAUser.objects.filter(pk=victim.id).exists()
    page = client.get(response["Location"]).content.decode("utf-8")
    assert "已删除 0 个账号。" in page
    assert "权限高于当前账号，不能删除" in page


def test_account_manager_cannot_grant_groups_beyond_self(db):
    actor_group = (
        set(perms_cat.DEFAULT_GROUPS["reporter"]["perms"]) | {"users.manage"}
    )
    rbac.save_group("bulk_account_mgr", "账号主管", actor_group)
    manager = OAUser.objects.create(username="__bulk_mgr__")
    client = _client(manager, "bulk_account_mgr")

    target = OAUser.objects.create(username="__bulk_target__")
    rbac.set_user_group(target.id, "reporter")
    admin = OAUser.objects.create(username="__bulk_high_admin__")
    rbac.set_user_group(admin.id, "admin")
    rbac.bust_cache()

    # 可授予不高于自身权限的 reporter 组
    created = client.post(reverse("user_list"), {
        "action": "create_users",
        "usernames": "__bulk_made__",
        "group": "reporter",
        "password": "BatchPass#2026",
        "password2": "BatchPass#2026",
    })
    assert created.status_code == 302
    made = OAUser.objects.get(username="__bulk_made__")
    assert rbac.group_key_for(made) == "reporter"

    # 不能批量创建 admin 组账号
    escalated = client.post(reverse("user_list"), {
        "action": "create_users",
        "usernames": "__bulk_admin_new__",
        "group": "admin",
        "password": "BatchPass#2026",
        "password2": "BatchPass#2026",
    })
    assert escalated.status_code == 200
    assert "无权授予该身份组" in escalated.content.decode("utf-8")
    assert not OAUser.objects.filter(username="__bulk_admin_new__").exists()

    # 不能编辑/删除权限高于自己的 admin 账号
    denied_page = client.get(reverse("user_edit", args=[admin.id]))
    assert denied_page.status_code == 302
    assert "msg=denied" in denied_page["Location"]
    deleted = client.post(reverse("user_delete", args=[admin.id]))
    assert deleted.status_code == 302 and "msg=denied" in deleted["Location"]
    assert OAUser.objects.filter(pk=admin.id).exists()

    # 可管理 reporter 账号，但不能借改身份组提权
    edit_page = client.get(reverse("user_edit", args=[target.id]))
    assert edit_page.status_code == 200
    edit_html = edit_page.content.decode("utf-8")
    assert '<option value="editor"' not in edit_html
    promote = client.post(reverse("user_edit", args=[target.id]), {
        "username": target.username, "group": "editor",
        "password": "", "password2": "",
    })
    assert promote.status_code == 200
    assert "无权授予该身份组" in promote.content.decode("utf-8")
    target.refresh_from_db()
    assert rbac.group_key_for(target) == "reporter"


def test_user_list_renders_bulk_controls_by_permission(db):
    _admin, admin_client = _admin_client(db)
    html = admin_client.get(reverse("user_list")).content.decode("utf-8")
    assert 'id="usersBulkForm"' in html
    assert 'id="userAll"' in html
    assert 'id="userBulkArchive"' in html
    assert 'id="userBulkRestore"' in html
    assert 'id="userBulkDelete"' in html
    assert 'id="userBatchNewDialog"' in html
    assert "稿件数据" in html

    operator = OAUser.objects.create(username="__bulk_ui_admin__")
    rbac.save_group("bulk_ui_admin", "账号管理员", {"users.manage"})
    operator_client = _client(operator, "bulk_ui_admin")
    op_html = operator_client.get(reverse("user_list")).content.decode("utf-8")
    assert 'id="userBulkDelete"' in op_html
    assert 'id="userBulkArchive"' not in op_html
    assert 'id="userBulkRestore"' not in op_html


def test_bulk_no_selection_redirects_with_message(db):
    _admin, client = _admin_client(db)
    response = client.post(reverse("user_bulk"), {"action": "delete_users"})
    assert response.status_code == 302
    assert "msg=no_selection" in response["Location"]
    page = client.get(response["Location"]).content.decode("utf-8")
    assert "请先勾选要处理的账号。" in page
