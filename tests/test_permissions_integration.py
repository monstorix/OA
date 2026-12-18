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
    tags = viewer_client.get(reverse("tags_list"))
    assert tags.status_code == 302 and "denied=area" in tags["Location"]


def test_batch_bar_actions_follow_permissions(viewer_client, editor_client):
    viewer_html = viewer_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "打印审播单" not in viewer_html
    assert "加入串联单" not in viewer_html
    assert "打包下载" not in viewer_html

    editor_html = editor_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "打印审播单" in editor_html
    assert "加入串联单" in editor_html
    assert "打包下载" in editor_html
