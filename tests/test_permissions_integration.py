"""新功能权限适配（独立 PG 测试库）。

验证权限目录里的键真正生效，而不是只在导航里隐藏入口：
    pytest -m integration tests/test_permissions_integration.py
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac
from core.auth import populate_session
from core.models import Doc, OAUser, Rundown

pytestmark = pytest.mark.integration


def _client(uid: int) -> Client:
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


@pytest.fixture
def editor_client(db):
    user = OAUser.objects.create(username="__perm_editor__")
    rbac.set_user_group(user.id, "editor")
    rbac.bust_cache()
    return _client(user.id)


@pytest.fixture
def viewer_client(db):
    """只有稿件查看权：用来验证各功能入口的守门。"""
    user = OAUser.objects.create(username="__perm_viewer__")
    rbac.save_group("viewer_only", "只读", {"docs.view"})
    rbac.set_user_group(user.id, "viewer_only")
    rbac.bust_cache()
    return _client(user.id)


@pytest.fixture
def rundown_viewer_client(db):
    """可查看/导出串联单，但不能编排。"""
    user = OAUser.objects.create(username="__perm_rd_viewer__")
    rbac.save_group("rd_viewer", "排单查看", {"rundown.use"})
    rbac.set_user_group(user.id, "rd_viewer")
    rbac.bust_cache()
    return _client(user.id)


def _denied(response) -> bool:
    return response.status_code in (302, 403) and (
        "denied" in response.get("Location", "") or response.status_code == 403)


def test_template_workbench_requires_templates_manage(viewer_client, editor_client):
    assert viewer_client.get(reverse("templates")).status_code == 403
    assert editor_client.get(reverse("templates")).status_code == 200


def test_user_edit_page_form_pilot(db):
    """账号编辑单页试点：UserEditForm 校验与保存行为不变。"""
    admin = OAUser.objects.create(username="__edit_admin__")
    rbac.set_user_group(admin.id, "admin")
    rbac.bust_cache()
    target = OAUser.objects.create(username="__edit_target__")
    client = _client(admin.id)

    page = client.get(reverse("user_edit", args=[target.id]))
    assert page.status_code == 200
    assert "编辑用户" in page.content.decode("utf-8")

    invalid = client.post(reverse("user_edit", args=[target.id]), {
        "username": "", "group": "reporter", "password": "", "password2": "",
    })
    assert invalid.status_code == 200
    assert "用户名不能为空" in invalid.content.decode("utf-8")

    saved = client.post(reverse("user_edit", args=[target.id]), {
        "username": "__edit_target_2__", "group": "editor",
        "password": "", "password2": "",
    })
    assert saved.status_code == 302 and "msg=saved" in saved["Location"]
    target.refresh_from_db()
    assert target.username == "__edit_target_2__"
    assert rbac.group_key_for(target) == "editor"


def test_secondary_nav_highlights_nested_pages(db):
    """嵌套页（令牌新增、栏目字典、公开接口说明）应沿用所属分组的二级导航。"""
    import re

    admin = OAUser.objects.create(username="__nav_admin__")
    rbac.set_user_group(admin.id, "admin")
    rbac.bust_cache()
    client = _client(admin.id)

    for url_name, active_url_name in (
        ("api_token_new", "api_tokens"),
        ("templates_columns", "templates"),
        ("api_docs", "api_tokens"),
    ):
        html = client.get(reverse(url_name)).content.decode("utf-8")
        assert '<nav class="app-subnav' in html, url_name
        match = re.search(
            r'<a class="nav-link active" href="([^"]+)"[^>]*aria-current="page"',
            html,
        )
        assert match and match.group(1) == reverse(active_url_name), url_name


def test_roles_forms_new_save_and_delete(db):
    admin = OAUser.objects.create(username="__roles_form_admin__")
    rbac.set_user_group(admin.id, "admin")
    rbac.bust_cache()
    client = _client(admin.id)

    bad = client.post(reverse("roles_page"), {
        "action": "new_group", "key": "Bad Key!", "label": "x",
    })
    assert bad.status_code == 200
    assert "组标识只能用小写字母" in bad.content.decode("utf-8")

    created = client.post(reverse("roles_page"), {
        "action": "new_group", "key": "form_group", "label": "表单组",
    })
    assert created.status_code == 302 and "msg=created" in created["Location"]
    assert rbac.group_spec("form_group", force=True) is not None

    saved = client.post(reverse("roles_page"), {
        "action": "save_group", "key": "form_group", "label": "表单组2",
        "perm": ["docs.view", "bogus.perm"],
    })
    assert saved.status_code == 302 and "msg=saved" in saved["Location"]
    spec = rbac.group_spec("form_group", force=True)
    assert spec["label"] == "表单组2"
    assert spec["perms"] == {"docs.view"}

    builtin = client.post(reverse("roles_page"), {
        "action": "delete_group", "key": "reporter",
    })
    assert builtin.status_code == 200
    assert "内置组不能删除" in builtin.content.decode("utf-8")

    deleted = client.post(reverse("roles_page"), {
        "action": "delete_group", "key": "form_group",
    })
    assert deleted.status_code == 302 and "msg=deleted" in deleted["Location"]
    assert rbac.group_spec("form_group", force=True) is None


def test_rundown_view_and_edit_are_split(viewer_client, rundown_viewer_client):
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 9), title="权限测试单", colname="时政",
        create_time=datetime(2026, 11, 9, 8, 0), creator_name="测试",
    )
    # 无 rundown.use/edit：列表与复制都拒绝
    assert viewer_client.get(reverse("rd_list")).status_code == 302
    assert viewer_client.get(reverse("rd_text", args=[rundown.id])).status_code == 302
    # 仅 rundown.use：可看、可复制，但创建/删除被拒
    assert rundown_viewer_client.get(reverse("rd_list")).status_code == 200
    assert rundown_viewer_client.get(reverse("rd_text", args=[rundown.id])).status_code == 200
    assert rundown_viewer_client.post(
        reverse("rd_create"), {"rdate": "2026-11-10", "title": "越权单"}).status_code == 302
    assert rundown_viewer_client.post(
        reverse("rd_delete", args=[rundown.id])).status_code == 302


def test_docform_output_requires_docform_use(viewer_client, editor_client):
    response = viewer_client.get(reverse("docform_print") + "?ids=1")
    assert _denied(response)
    assert editor_client.get(reverse("docform_print") + "?ids=1").status_code == 302


def test_docs_export_and_print_require_docs_export(viewer_client):
    reporter = OAUser.objects.create(username="__perm_reporter_a__")
    doc = Doc.objects.create(
        title="权限测试稿", reporter=reporter, platform_id="standard", status=0, ver=1,
        submitted_at=datetime.now(),
    )
    assert _denied(viewer_client.get(reverse("docs_batch_download") + "?ids=1"))
    assert _denied(viewer_client.post(reverse("docs_export_docx"), {
        "DocTitle": "导出", "EditorContent": "<p>正文</p>"}))
    assert _denied(viewer_client.get(reverse("docs_print_doc", args=[doc.id])))


def test_docs_row_actions_require_their_permissions(viewer_client):
    reporter = OAUser.objects.create(username="__perm_reporter_b__")
    doc = Doc.objects.create(
        title="权限测试稿2", reporter=reporter, platform_id="standard", status=0, ver=1,
        submitted_at=datetime.now(),
    )
    review = viewer_client.post(reverse("docs_review", args=[doc.id, 1]))
    assert review.status_code == 302 and "denied=review" in review["Location"]
    delete = viewer_client.post(reverse("docs_delete", args=[doc.id]))
    assert delete.status_code == 302 and "denied=del" in delete["Location"]
    tag = viewer_client.post(reverse("docs_batch_tag"), {"ids": str(doc.id), "tagid": "1"})
    assert tag.status_code == 302 and "denied=area" in tag["Location"]


def test_search_scores_tags_require_their_permissions(viewer_client):
    assert viewer_client.get(reverse("doc_search") + "?q=1").status_code == 403
    assert viewer_client.get(reverse("scores")).status_code == 403
    assert viewer_client.get(reverse("tags_list")).status_code == 403


def test_batch_bar_actions_follow_permissions(viewer_client, editor_client):
    viewer_html = viewer_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "打印审播单" not in viewer_html
    assert "加入串联单" not in viewer_html
    assert "打包下载" not in viewer_html

    editor_html = editor_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "打印审播单" in editor_html
    assert "加入串联单" in editor_html
    assert "打包下载" in editor_html


def test_review_flows_requires_review_manage(db):
    """审核流程配置已从 roles.manage 拆出，使用独立的 review.manage。"""
    admin = OAUser.objects.create(username="__rv_admin__")
    rbac.set_user_group(admin.id, "admin")
    roles_only = OAUser.objects.create(username="__rv_roles__")
    rbac.save_group("rv_roles", "旧权限组", {"roles.manage"})
    rbac.set_user_group(roles_only.id, "rv_roles")
    review_only = OAUser.objects.create(username="__rv_review__")
    rbac.save_group("rv_review", "流程配置", {"review.manage"})
    rbac.set_user_group(review_only.id, "rv_review")
    editor = OAUser.objects.create(username="__rv_editor__")
    rbac.set_user_group(editor.id, "editor")
    rbac.bust_cache()

    assert _client(admin.id).get(reverse("review_flows")).status_code == 200
    assert _client(editor.id).get(reverse("review_flows")).status_code == 403
    roles_client = _client(roles_only.id)
    assert roles_client.get(reverse("roles_page")).status_code == 200
    assert roles_client.get(reverse("review_flows")).status_code == 403
    review_client = _client(review_only.id)
    assert review_client.get(reverse("review_flows")).status_code == 200
    assert review_client.get(reverse("roles_page")).status_code == 403
    # 导航同样按新权限过滤
    assert reverse("review_flows") not in roles_client.get(
        reverse("roles_page")
    ).content.decode("utf-8")
    assert reverse("review_flows") in review_client.get(
        reverse("review_flows")
    ).content.decode("utf-8")


def test_doc_history_visible_for_view_scope(db):
    """稿件记录页采用「可见即可看」：docs.view + 可见范围即可访问。"""
    owner = OAUser.objects.create(username="__hist_owner__")
    doc = Doc.objects.create(
        title="记录可见性测试稿", reporter=owner, platform_id="standard",
        status=0, ver=1, submitted_at=datetime.now(),
    )
    viewer = OAUser.objects.create(username="__hist_viewer__")
    rbac.save_group("hist_viewer", "只读", {"docs.view"})
    rbac.set_user_group(viewer.id, "hist_viewer")
    scoped = OAUser.objects.create(username="__hist_scoped__")
    rbac.save_group("hist_scoped", "只读全量", {"docs.view", "search.scope.all"})
    rbac.set_user_group(scoped.id, "hist_scoped")
    rbac.bust_cache()

    viewer_client = _client(viewer.id)
    own_denied = viewer_client.get(reverse("docs_history", args=[doc.id]))
    assert own_denied.status_code == 302
    assert "denied=view" in own_denied["Location"]

    scoped_client = _client(scoped.id)
    page = scoped_client.get(reverse("docs_history", args=[doc.id]))
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "稿件记录" in html
    assert "返回查看" in html
    assert "返回编辑" not in html
    # 无编辑权时列表默认只看本人；切换到全部范围后列表入口指向只读查看页
    default_list_html = scoped_client.get(reverse("docs_list")).content.decode("utf-8")
    assert reverse("docs_edit", args=[doc.id]) not in default_list_html
    list_html = scoped_client.get(
        reverse("docs_list") + "?scope=all"
    ).content.decode("utf-8")
    assert reverse("docs_edit", args=[doc.id]) in list_html
    assert "只读查看（不可修改）" in list_html
    assert "data-pv=" not in list_html


def test_manage_home_cards_follow_permissions(db):
    """管理概览显示系统动态入口，且不暴露当前账号无权进入的页面。"""
    operator = OAUser.objects.create(username="__home_operator__")
    rbac.save_group("home_operator", "站点维护", {"sysinfo.view", "site.manage"})
    rbac.set_user_group(operator.id, "home_operator")
    rbac.bust_cache()
    html = _client(operator.id).get(reverse("manage_home")).content.decode("utf-8")
    assert reverse("site_settings") in html
    assert "系统动态" in html and reverse("system_logs") in html
    assert reverse("user_list") not in html
    assert reverse("roles_page") not in html
    assert reverse("tags_list") not in html
    assert "待关注" in html and "工作台入口" not in html


def test_roles_page_blocks_privilege_escalation_and_self_lockout(db):
    admin = OAUser.objects.create(username="__role_admin__")
    rbac.set_user_group(admin.id, "admin")
    deputy = OAUser.objects.create(username="__role_deputy__")
    rbac.save_group("role_deputy", "权限助理", {"roles.manage", "users.manage"})
    rbac.set_user_group(deputy.id, "role_deputy")
    rbac.bust_cache()
    admin_client = _client(admin.id)
    deputy_client = _client(deputy.id)

    # 自定义角色管理员看不到/改不了权限更高的 admin 组
    page = deputy_client.get(reverse("roles_page")).content.decode("utf-8")
    assert "?g=admin" not in page
    blocked = deputy_client.post(reverse("roles_page"), {
        "action": "save_group", "key": "admin", "label": "管理员",
        "perm": ["roles.manage"],
    })
    assert blocked.status_code == 200
    assert "无权管理该身份组" in blocked.content.decode("utf-8")
    admin_spec = rbac.group_spec("admin", force=True)
    assert "docs.view" in admin_spec["perms"]

    # 不能授予自身未持有的权限
    overreach = deputy_client.post(reverse("roles_page"), {
        "action": "save_group", "key": "role_deputy", "label": "权限助理",
        "perm": ["roles.manage", "docs.delete"],
    })
    assert overreach.status_code == 200
    assert "不能授予自身未持有的权限" in overreach.content.decode("utf-8")
    assert rbac.group_spec("role_deputy", force=True)["perms"] == {
        "roles.manage", "users.manage",
    }

    # 不能移除自己的 roles.manage
    self_lock = deputy_client.post(reverse("roles_page"), {
        "action": "save_group", "key": "role_deputy", "label": "权限助理",
        "perm": ["users.manage"],
    })
    assert self_lock.status_code == 200
    assert "不能移除当前账号的「权限设置」权限" in self_lock.content.decode("utf-8")
    assert "roles.manage" in rbac.group_spec("role_deputy", force=True)["perms"]

    # 不能删除当前账号所属的身份组
    del_own = deputy_client.post(reverse("roles_page"), {
        "action": "delete_group", "key": "role_deputy",
    })
    assert del_own.status_code == 200
    assert "不能删除当前账号所属的身份组" in del_own.content.decode("utf-8")
    assert rbac.group_exists("role_deputy", force=True)

    # 不能把自己改成无权限设置权限的组
    demote = admin_client.post(reverse("roles_page"), {
        "action": "save_users", "user:%d" % admin.id: "",
    })
    assert demote.status_code == 200
    assert "不能把自己的账号改成没有「权限设置」权限的组" in demote.content.decode("utf-8")
    assert rbac.group_key_for(OAUser.objects.get(pk=admin.id)) == "admin"

    # 按用户指派同样拒绝授予超出自身权限的组
    deputy_demote = deputy_client.post(reverse("roles_page"), {
        "action": "save_users", "user:%d" % deputy.id: "reporter",
    })
    assert deputy_demote.status_code == 200
    assert "超出当前账号权限范围" in deputy_demote.content.decode("utf-8")
    assert rbac.group_key_for(OAUser.objects.get(pk=deputy.id)) == "role_deputy"


def test_edit_page_export_buttons_follow_docs_export(db):
    owner = OAUser.objects.create(username="__export_owner__")
    doc = Doc.objects.create(
        title="编辑页导出权限测试稿", reporter=owner, platform_id="standard",
        status=0, ver=1, submitted_at=datetime.now(),
    )
    editor = OAUser.objects.create(username="__export_editor__")
    rbac.save_group(
        "export_editor", "仅编辑",
        {"docs.view", "docs.edit.any"},
    )
    rbac.set_user_group(editor.id, "export_editor")
    rbac.bust_cache()
    client = _client(editor.id)
    html = client.get(reverse("docs_edit", args=[doc.id])).content.decode("utf-8")
    assert 'form="docPrintForm"' not in html
    assert "下载文档" not in html

    full_editor = _client(editor.id)
    rbac.save_group(
        "export_editor", "仅编辑",
        {"docs.view", "docs.edit.any", "docs.export"},
    )
    rbac.bust_cache()
    full_html = full_editor.get(reverse("docs_edit", args=[doc.id])).content.decode("utf-8")
    assert 'form="docPrintForm"' in full_html
    assert "下载文档" in full_html
