"""权限口径/范围端点/落地页与兼容键退役集成测试（独立 PG 测试库）。"""

from __future__ import annotations

import io
from datetime import date, datetime
from decimal import Decimal

import pytest
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import permissions as perms_cat
from core import rbac
from core.auth import populate_session
from core.models import (
    Doc,
    DocReporter,
    DocRevision,
    DocTag,
    OAUser,
    Rundown,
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


def _group(key: str, label: str, perms: set[str]) -> None:
    rbac.save_group(key, label, perms)


def _user(name: str, group_key: str, label: str = "测试组", perms: set[str] | None = None) -> OAUser:
    if perms is not None:
        _group(group_key, label, perms)
    user = OAUser.objects.create(username=name)
    rbac.set_user_group(user.id, group_key)
    return user


def test_retired_compat_keys_and_rundown_dependency(db):
    assert "docform.meta" not in perms_cat.ALL_PERMS
    assert "tags.attach" not in perms_cat.ALL_PERMS
    ct = ContentType.objects.get(app_label="core", model="rbac")
    from django.contrib.auth.models import Permission

    assert not Permission.objects.filter(
        content_type=ct, codename__in=["docform.meta", "tags.attach"]
    ).exists()

    _group("lg_retire", "退役测试", {"docform.meta", "tags.attach", "rundown.edit"})
    perms = rbac.group_spec("lg_retire", force=True)["perms"]
    assert perms == {"rundown.edit", "rundown.use"}
    user = _user("__lg_retire__", "lg_retire")
    # 旧键不再生效，后端不再放行
    user = OAUser.objects.get(pk=user.id)
    assert not rbac.has_perm(user, "docform.meta")
    assert not rbac.has_perm(user, "tags.attach")
    client = _client(user)
    assert client.get(reverse("docform_proof_data") + "?ids=1").status_code == 302

    # 数据迁移：旧组上的兼容键迁到替代键并清理退役键
    import importlib

    from django.apps import apps
    from django.contrib.auth.models import Group, Permission

    migration = importlib.import_module(
        "core.migrations.0033_retire_compat_permissions"
    )
    meta, _ = Permission.objects.get_or_create(
        content_type=ct, codename="docform.meta", defaults={"name": "旧审播单"}
    )
    attach, _ = Permission.objects.get_or_create(
        content_type=ct, codename="tags.attach", defaults={"name": "旧归类"}
    )
    r_edit, _ = Permission.objects.get_or_create(
        content_type=ct, codename="rundown.edit", defaults={"name": "编排"}
    )
    legacy_group = Group.objects.create(name="lg_migrate_group")
    legacy_group.permissions.set([meta, attach, r_edit])
    migration.retire_permissions(apps, None)
    migrated = set(
        legacy_group.permissions.values_list("codename", flat=True)
    )
    assert {"docform.use", "docs.tag", "rundown.use", "rundown.edit"} <= migrated
    assert not ({"docform.meta", "tags.attach"} & migrated)


def test_scoped_write_preview_and_output_endpoints(db):
    _group("sc_limited", "本人范围全工具", {
        "docs.view", "docs.tag", "docs.delete", "docs.export",
        "rundown.use", "rundown.edit", "docform.use",
        "scores.view", "scores.edit",
    })
    lim = _user("__sc_lim__", "sc_limited")
    other = _user("__sc_other__", "reporter")
    now = datetime.now()
    own_doc = Doc.objects.create(
        title="__sc_own_doc__", content="<p>own</p>", reporter=lim,
        platform_id="standard", status=1, ver=1, submitted_at=now,
    )
    other_doc = Doc.objects.create(
        title="__sc_other_doc__", content="<p>other</p>", reporter=other,
        platform_id="standard", status=1, ver=1, submitted_at=now,
    )
    DocReporter.objects.create(doc=own_doc, user=lim, score=None)
    DocReporter.objects.create(doc=other_doc, user=other, score=None)
    tag = Tag.objects.create(name="__sc_tag__", kind=2)
    rbac.bust_cache()
    client = _client(lim)

    # 批量挂接标签：只处理自己可见的稿件
    client.post(reverse("docs_batch_tag"), {
        "ids": f"{own_doc.id},{other_doc.id}", "tagid": str(tag.id), "next": "/docs/",
    })
    assert DocTag.objects.filter(doc_id=own_doc.id, tag_id=tag.id).exists()
    assert not DocTag.objects.filter(doc_id=other_doc.id, tag_id=tag.id).exists()

    # 批量归类预览：不返回范围外稿件
    preview = client.get(
        reverse("docs_batch_classify_preview"),
        {"ids": f"{own_doc.id},{other_doc.id}"},
    )
    assert preview.status_code == 200
    row_ids = [row["id"] for row in preview.json()["rows"]]
    assert own_doc.id in row_ids and other_doc.id not in row_ids

    # 批处理应用：不改范围外平台
    client.post(reverse("docs_batch_classify_apply"), {
        "ids": f"{own_doc.id},{other_doc.id}",
        "apply_platform": "1", "apply_type": "1", "apply_columns": "1", "next": "/docs/",
    })
    other_doc.refresh_from_db()
    assert other_doc.platform_id == "standard"

    # 串联单拣选/追加/单篇加入：只允许可见稿件
    picked = client.get(reverse("rd_pick"), {"kw": "__sc_"})
    ids = [row["id"] for row in picked.json()["items"]]
    assert own_doc.id in ids and other_doc.id not in ids
    rundown = Rundown.objects.create(
        rdate=date.today(), title="__sc_rd__", colname="", create_time=now, creator_name="lim",
    )
    appended = client.post(reverse("rd_append_docs"), {
        "rd": str(rundown.id), "ids": f"{own_doc.id},{other_doc.id}",
    })
    assert appended.status_code == 200
    assert appended.json()["added"] == 1
    add_other = client.post(reverse("rd_add_doc", args=[rundown.id]), {"doc_id": str(other_doc.id)})
    assert add_other.status_code == 404

    # 审播单校订/输出：范围外 id 不返回、不输出
    proof_other = client.get(reverse("docform_proof_data") + f"?ids={other_doc.id}")
    assert proof_other.status_code == 400
    proof_own = client.get(reverse("docform_proof_data") + f"?ids={own_doc.id}")
    assert proof_own.status_code == 200
    assert proof_own.json()["rows"][0]["id"] == own_doc.id
    print_other = client.get(reverse("docform_print") + f"?ids={other_doc.id}")
    assert print_other.status_code == 302 and print_other["Location"] == reverse("docs_list")

    # 计分保存：范围外稿件跳过
    month = now.strftime("%Y-%m")
    resp = client.post(reverse("scores_save"), {
        "m": month,
        "pairs": f"{own_doc.id}_{lim.id},{other_doc.id}_{other.id}",
        f"s_{own_doc.id}_{lim.id}": "3",
        f"s_{other_doc.id}_{other.id}": "3",
    })
    assert resp.status_code == 302
    assert "saved=1" in resp["Location"] and "skipped=1" in resp["Location"]
    assert DocReporter.objects.get(doc=own_doc, user=lim).score == Decimal("3")
    assert DocReporter.objects.get(doc=other_doc, user=other).score is None

    # 月报导出：仅本人范围
    from openpyxl import load_workbook

    report = client.get(reverse("score_report") + "?m=" + month)
    assert report.status_code == 200
    wb = load_workbook(io.BytesIO(report.content))
    values = [
        str(cell.value)
        for ws in wb
        for row in ws.iter_rows()
        for cell in row
        if cell.value is not None
    ]
    assert any("__sc_own_doc__" in v for v in values)
    assert not any("__sc_other_doc__" in v for v in values)

    # 删除：范围外稿件拒绝且不软删
    denied_del = client.post(reverse("docs_delete", args=[other_doc.id]))
    assert denied_del.status_code == 302 and "denied=view" in denied_del["Location"]
    other_doc.refresh_from_db()
    assert other_doc.deleted_at is None


def test_landing_back_links_and_manage_hub_follow_permissions(db):
    site_user = _user("__lg_site__", "lg_site", "站点维护", {"site.manage"})
    client = _client(site_user)
    # 无 docs.view：首页/登录落地到首个可见导航（站点设置），不再固定稿件库 403
    home = client.get(reverse("home"))
    assert home.status_code == 302
    assert home["Location"] == reverse("site_settings")
    site_page = client.get(reverse("site_settings"))
    assert site_page.status_code == 200
    site_html = site_page.content.decode("utf-8")
    assert reverse("manage_home") not in site_html

    # 403 页返回首个可见页面，不提供会再次 403 的稿件库链接
    forbidden = client.get(reverse("user_list"))
    assert forbidden.status_code == 403
    forbidden_html = forbidden.content.decode("utf-8")
    assert reverse("site_settings") in forbidden_html
    assert reverse("docs_list") not in forbidden_html

    # 回收站是稿件库附属设施：不占独立子导航，访问时副导航高亮稿件库
    rec_user = _user(
        "__lg_recycle__", "lg_recycle", "回收站",
        {"docs.view", "docs.recycle.view"},
    )
    rec_client = _client(rec_user)
    rec_home = rec_client.get(reverse("home"))
    assert rec_home.status_code == 302
    assert rec_home["Location"] == reverse("docs_list")
    rec_list_html = rec_client.get(reverse("docs_list")).content.decode("utf-8")
    assert reverse("recycle_view") in rec_list_html
    rec_page = rec_client.get(reverse("recycle_view"))
    assert rec_page.status_code == 200
    rec_html = rec_page.content.decode("utf-8")
    import re

    subnav = re.search(r'<nav class="app-subnav.*?</nav>', rec_html, re.S)
    assert subnav and "回收站" not in subnav.group(0)
    assert reverse("recycle_view") not in subnav.group(0)
    active = re.search(
        r'<a class="nav-link active" href="([^"]+)"[^>]*aria-current="page"',
        subnav.group(0),
    )
    assert active and active.group(1) == reverse("docs_list")

    # 仅回收站权限不再拥有独立子导航/落地页（入口依附稿件库）
    rec_only = _user(
        "__lg_recycle_only__", "lg_recycle_only", "仅回收站",
        {"docs.recycle.view"},
    )
    rec_only_client = _client(rec_only)
    rec_only_home = rec_only_client.get(reverse("home"))
    assert rec_only_home.status_code == 302
    assert rec_only_home["Location"] != reverse("recycle_view")
    rec_only_page = rec_only_client.get(reverse("recycle_view"))
    assert rec_only_page.status_code == 200
    rec_only_html = rec_only_page.content.decode("utf-8")
    assert 'class="app-subnav' not in rec_only_html
    assert 'href="/docs/"' not in rec_only_html

    # 仅 sysinfo.view：概览页头不显示无权的站点设置，但可进入系统日志；
    # 概览不再聚合成总入口九宫格：审核流程留在组织流程导航，存储池通过冷备关注卡进入
    sys_user = _user("__lg_sys__", "lg_sys", "概览", {"sysinfo.view"})
    sys_html = _client(sys_user).get(reverse("manage_home")).content.decode("utf-8")
    assert reverse("site_settings") not in sys_html
    assert reverse("system_logs") in sys_html
    admin = _user("__lg_admin__", "admin")
    admin_html = _client(admin).get(reverse("manage_home")).content.decode("utf-8")
    assert reverse("archive_view") in admin_html
    assert reverse("system_logs") in admin_html
    assert "工作台入口" not in admin_html and "待关注" in admin_html


def test_edit_only_account_can_open_history(db):
    edit_user = _user("__lg_editonly__", "lg_editonly", "仅编辑", {"docs.edit.own"})
    doc = Doc.objects.create(
        title="仅编辑记录测试稿", content="<p>x</p>", reporter=edit_user,
        platform_id="standard", status=1, ver=1, submitted_at=datetime.now(),
    )
    DocRevision.objects.create(
        doc=doc, ver=1, editor=edit_user, editor_name=edit_user.username,
        edit_time=datetime.now(), content="<p>x</p>",
    )
    rbac.bust_cache()
    client = _client(edit_user)
    page = client.get(reverse("docs_edit", args=[doc.id]))
    assert page.status_code == 200
    assert reverse("docs_history", args=[doc.id]) in page.content.decode("utf-8")
    history = client.get(reverse("docs_history", args=[doc.id]))
    assert history.status_code == 200
    assert "返回编辑" in history.content.decode("utf-8")
