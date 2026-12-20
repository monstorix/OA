"""系统操作日志集成用例（独立 PG 测试库）。

覆盖：日志页权限/筛选/分页、管理概览系统动态、各管理写操作落日志与脱敏、
存储池/回收站动作、存量 specialization 台账回填。
"""

from __future__ import annotations

import importlib
import json
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.db import connection
from django.test import Client
from django.urls import reverse

from core import rbac, syslog
from core.api import tokens as api_tokens
from core.api.policy import all_data_scope
from core.auth import populate_session
from core.models import (
    ApiToken,
    ApiTokenAudit,
    Doc,
    DocPoolLog,
    OAUser,
    SystemLog,
    Tag,
)

pytestmark = pytest.mark.integration


def _client(user: OAUser) -> Client:
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=user.id))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _admin(name: str = "__syslog_admin__") -> OAUser:
    user = OAUser.objects.create(username=name)
    rbac.set_user_group(user.id, "admin")
    rbac.bust_cache()
    return user


def _group_user(name: str, key: str, label: str, perms: set[str]) -> OAUser:
    rbac.save_group(key, label, perms)
    user = OAUser.objects.create(username=name)
    rbac.set_user_group(user.id, key)
    rbac.bust_cache()
    return user


def test_logs_page_permissions_filters_and_pagination_and_manage_preview(db):
    admin = _admin()
    sys_user = _group_user(
        "__syslog_sys__", "log_sys", "系统只读", {"sysinfo.view"}
    )
    reporter = _group_user(
        "__syslog_rep__", "log_rep", "日志范围外", {"docs.view"}
    )
    admin_client = _client(admin)

    assert _client(reporter).get(reverse("system_logs")).status_code == 403
    page = _client(sys_user).get(reverse("system_logs"))
    assert page.status_code == 200
    assert "系统日志" in page.content.decode("utf-8")

    # 直接写入不同分类/操作人/时间的日志，验证服务端筛选
    syslog.log_event(
        actor=admin, category="site", action="site.update",
        summary="保存站点信息：站点名称「甲」→「乙」",
        created_at=datetime(2026, 12, 1, 9, 0),
    )
    syslog.log_event(
        actor=admin, category="pool", action="pool.archive",
        summary="移入冷备 2 篇：按记者",
        target_type="pool", target_label="按记者",
        created_at=datetime(2026, 12, 10, 9, 0),
    )
    syslog.log_event(
        actor_id=None, actor_name="外部脚本", category="doc",
        action="doc.recycle.purge",
        summary="彻底删除回收站稿件 #9「旧稿」",
        created_at=datetime(2026, 12, 15, 9, 0),
    )
    other = _admin("__syslog_other__")
    syslog.log_event(
        actor=other, category="pool", action="pool.restore",
        summary="移回热区 1 篇：按日期",
        created_at=datetime(2026, 12, 20, 9, 0),
    )

    html = admin_client.get(
        reverse("system_logs") + "?category=pool"
    ).content.decode("utf-8")
    assert "移入冷备 2 篇" in html and "移回热区 1 篇" in html
    assert "保存站点信息" not in html and "彻底删除回收站稿件" not in html

    html = admin_client.get(
        reverse("system_logs") + "?category=pool&actor=__syslog_other__"
    ).content.decode("utf-8")
    assert "移回热区 1 篇" in html and "移入冷备 2 篇" not in html

    html = admin_client.get(
        reverse("system_logs") + "?q=%E5%BD%BB%E5%BA%95%E5%88%A0%E9%99%A4"
    ).content.decode("utf-8")
    assert "彻底删除回收站稿件" in html and "移入冷备" not in html

    html = admin_client.get(
        reverse("system_logs") + "?from=2026-12-10&to=2026-12-15"
    ).content.decode("utf-8")
    assert "移入冷备 2 篇" in html and "彻底删除回收站稿件" in html
    assert "保存站点信息" not in html and "移回热区 1 篇" not in html

    # 管理概览：显示最近系统动态与全部日志入口；无权限仍被拒
    manage = admin_client.get(reverse("manage_home")).content.decode("utf-8")
    assert "系统动态" in manage and "查看全部日志" in manage
    assert reverse("system_logs") in manage
    assert "移回热区 1 篇" in manage
    assert _client(reporter).get(reverse("manage_home")).status_code == 403

    # 分页：每页 20 条，第二页保留筛选条件
    for index in range(25):
        syslog.log_event(
            actor=admin, category="doc", action="doc.recycle.restore",
            summary="分页标记-%02d" % index,
            created_at=datetime(2026, 11, 1, 0, index % 60),
        )
    first = admin_client.get(
        reverse("system_logs") + "?category=doc"
    ).content.decode("utf-8")
    second = admin_client.get(
        reverse("system_logs") + "?category=doc&page=2"
    ).content.decode("utf-8")
    assert "分页标记-24" in first
    assert "分页标记-00" not in first
    assert "分页标记-00" in second
    assert "category=doc" in second


def test_management_writes_emit_logs_without_secrets(db):
    admin = _admin()
    client = _client(admin)

    # 站点设置：保存信息写摘要，重复保存不记
    before = SystemLog.objects.count()
    client.post(reverse("site_settings"), {
        "action": "info", "site_name": "日志测试站", "score_total": "10",
    })
    logs = list(SystemLog.objects.filter(category="site").order_by("-id"))
    assert logs and logs[0].action == "site.update"
    assert "站点名称" in logs[0].summary and "稿件满分" in logs[0].summary
    assert logs[0].detail["name_after"] == "日志测试站"
    count_after = SystemLog.objects.count()
    client.post(reverse("site_settings"), {
        "action": "info", "site_name": "日志测试站", "score_total": "10",
    })
    assert SystemLog.objects.count() == count_after, "未变更的保存不应记日志"

    # 账号新增 / 编辑改密 / 删除
    client.post(reverse("user_new"), {
        "username": "__log_created__",
        "password": "StrongPass123",
        "password2": "StrongPass123",
        "groups": ["reporter"],
    })
    target = OAUser.objects.get(username="__log_created__")
    created_log = SystemLog.objects.filter(action="user.create").latest("id")
    assert created_log.category == "user"
    assert "__log_created__" in created_log.summary
    raw = json.dumps(created_log.detail, ensure_ascii=False)
    assert "StrongPass123" not in raw and "password" not in raw

    client.post(
        reverse("user_edit", args=[target.id]),
        {
            "username": "__log_created__",
            "groups": ["editor"],
            "password": "NewStrongPass456",
            "password2": "NewStrongPass456",
        },
    )
    edited = SystemLog.objects.filter(action="user.update").latest("id")
    assert "重设密码" in edited.summary and "身份组" in edited.summary
    assert edited.detail["password_changed"] is True
    raw = json.dumps(edited.detail, ensure_ascii=False)
    assert "NewStrongPass456" not in raw and "NewStrongPass456" not in edited.summary

    client.post(reverse("user_delete", args=[target.id]))
    assert SystemLog.objects.filter(
        action="user.delete", target_label="__log_created__"
    ).exists()

    # 身份组调整
    extra = OAUser.objects.create(username="__log_assign__")
    rbac.set_user_group(extra.id, "reporter")
    client.post(reverse("roles_page"), {
        "action": "save_users",
        "next": "/roles/?view=users",
        "user:%d" % extra.id: ["editor"],
    })
    assigned = SystemLog.objects.filter(action="user.assign_groups").latest("id")
    assert "__log_assign__" in assigned.summary
    assert assigned.detail["changes"][0]["groups_after"] == ["editor"]

    # 审核流程新建与删除
    client.post(reverse("review_flows"), {
        "action": "create_flow", "name": "日志测试流程",
        "enabled": "1", "is_default": "",
    })
    assert SystemLog.objects.filter(
        action="review.flow.create", target_label="日志测试流程"
    ).exists()
    from core.models import ReviewFlow

    flow = ReviewFlow.objects.get(name="日志测试流程")
    client.post(reverse("review_flows"), {
        "action": "delete_flow", "flow_id": str(flow.id),
    })
    assert SystemLog.objects.filter(
        action="review.flow.delete", target_label="日志测试流程"
    ).exists()

    # 标签新增/删除
    client.post(reverse("tag_add"), {
        "name": "日志测试标签", "color": "#E5ECF9", "kind": "3",
    })
    tag = Tag.objects.get(name="日志测试标签")
    assert SystemLog.objects.filter(
        action="resource.tag.create", target_id=tag.id
    ).exists()
    client.post(reverse("tag_delete", args=[tag.id]), {})
    assert SystemLog.objects.filter(
        action="resource.tag.delete", target_label="日志测试标签"
    ).exists()

    # 静态令牌：摘要不泄露令牌值
    client.post(reverse("templates_tokens"), {
        "action": "static_token_save", "key": "log_test_token",
        "label": "日志测试令牌", "value": "secret-value-should-not-leak",
        "enabled": "1", "sortno": "1",
    })
    token_log = SystemLog.objects.filter(
        action="resource.static_token.create"
    ).latest("id")
    assert "日志测试令牌" in token_log.summary
    raw = json.dumps(token_log.detail, ensure_ascii=False)
    assert "secret-value-should-not-leak" not in token_log.summary
    assert "secret-value-should-not-leak" not in raw

    # API 令牌：签发 / 编辑 / 轮换 / 吊销均写摘要，不落明文
    raw_token, api_token = api_tokens.create(
        "日志接口令牌", ["docs.read"], "", all_data_scope(),
        admin.id, admin.username,
    )
    api_tokens.update(
        api_token.id, "日志接口令牌二", ["docs.read"], "", all_data_scope(),
        admin.id, admin.username,
    )
    rotated, _ = api_tokens.rotate(api_token.id, admin.id, admin.username)
    api_tokens.revoke(str(api_token.id), admin.id, admin.username)
    api_logs = list(SystemLog.objects.filter(category="api").order_by("id"))
    assert {item.action for item in api_logs} >= {
        "api.create", "api.update", "api.rotate", "api.revoke",
    }
    serialized = " ".join(
        item.summary + json.dumps(item.detail, ensure_ascii=False)
        for item in api_logs
    )
    assert raw_token not in serialized and rotated not in serialized
    assert "日志接口令牌" in api_logs[0].summary


def test_pool_recycle_and_archive_dialog(db):
    admin = _admin()
    client = _client(admin)
    reporter = OAUser.objects.create(username="__log_reporter__")
    rbac.set_user_group(reporter.id, "reporter")
    doc = Doc.objects.create(
        title="日志池稿件", content="<p>x</p>", reporter=reporter,
        platform_id="standard", status=1, ver=1, submitted_at=datetime.now(),
    )

    client.post(reverse("archive_apply"), {
        "mode": "reporter", "reporters": str(reporter.id), "action": "archive",
    })
    pool_log = SystemLog.objects.filter(action="pool.archive").latest("id")
    assert pool_log.category == "pool"
    assert "移入冷备 1 篇" in pool_log.summary
    assert pool_log.detail["doc_count"] == 1
    assert pool_log.detail["reporter_ids"] == [reporter.id]

    client.post(reverse("archive_apply"), {"action": "set_include", "on": "1"})
    include_log = SystemLog.objects.filter(action="pool.include").latest("id")
    assert "纳入查询" in include_log.summary

    html = client.get(reverse("archive_view")).content.decode("utf-8")
    assert 'id="poolLogDialog"' in html and "操作记录" in html
    assert "复用条件" in html and reverse("system_logs") + "?category=pool" in html
    assert "显示最近 2 条操作" in html
    assert "纳入查询" in html  # 页头开关仍可用

    # 回收站恢复 / 彻底删除
    doc.deleted_at = datetime.now()
    doc.deleted_by = admin
    doc.save(update_fields=["deleted_at", "deleted_by"])
    client.post(reverse("recycle_restore", args=[doc.id]))
    assert SystemLog.objects.filter(
        action="doc.recycle.restore", target_id=doc.id,
        summary__contains="日志池稿件",
    ).exists()
    doc.deleted_at = datetime.now()
    doc.save(update_fields=["deleted_at"])
    client.post(reverse("recycle_purge", args=[doc.id]))
    assert SystemLog.objects.filter(
        action="doc.recycle.purge", target_id=doc.id,
        summary__contains="日志池稿件",
    ).exists()


def test_backfill_pool_and_api_audit_into_system_log(db):
    admin = _admin()
    pool_row = DocPoolLog.objects.create(
        created_at=datetime(2026, 10, 1, 8, 30),
        user_id=admin.id, user_name=admin.username,
        action="archive", mode="reporter", cond_text="按记者：甲、乙",
        doc_count=3, reporter_ids="1,2",
    )
    api_token = ApiToken.objects.create(
        name="历史令牌", token_hash="a" * 64, scopes="docs.read",
        data_scope=all_data_scope(), created_by=admin, created_at=datetime.now(),
    )
    audit = ApiTokenAudit.objects.create(
        token=api_token, actor=admin, actor_name=admin.username,
        action="rotate",
        before_json={"name": "历史令牌", "scopes": ["docs.read"]},
        after_json={"name": "历史令牌", "scopes": ["docs.read"]},
    )
    migration = importlib.import_module("core.migrations.0034_system_log")
    migration.backfill_system_log(
        apps, SimpleNamespace(connection=connection)
    )

    pool_log = SystemLog.objects.filter(
        category="pool", action="pool.archive", created_at=pool_row.created_at
    ).latest("id")
    assert pool_log.actor_name == admin.username
    assert pool_log.summary == "移入冷备 3 篇：按记者：甲、乙"
    assert pool_log.detail["reporter_ids"] == [1, 2]
    assert pool_log.detail["mode"] == "reporter"

    api_log = SystemLog.objects.filter(
        category="api", target_id=api_token.id, action="api.rotate"
    ).latest("id")
    assert api_log.target_label == "历史令牌"
    assert "轮换明文 API 令牌「历史令牌」" in api_log.summary
    assert api_log.created_at == audit.created_at
