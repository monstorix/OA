"""只读查看入口与列表动作自适应集成测试（独立 PG 测试库）。"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlencode

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac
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


def _group(key: str, label: str, perms: set[str]) -> None:
    rbac.save_group(key, label, perms)


def _doc(reporter: OAUser, title: str) -> Doc:
    return Doc.objects.create(
        title=title, content="<p>正文</p>", reporter=reporter,
        platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
    )


def test_list_actions_and_readonly_entry_for_viewer(db):
    _group("ro_entry", "只读入口", {"docs.view"})
    _group("ro_entry_del", "只读带删除", {"docs.view", "docs.delete"})
    viewer = OAUser.objects.create(username="__ro_entry_user__")
    rbac.set_user_group(viewer.id, "ro_entry")
    deleter = OAUser.objects.create(username="__ro_entry_del__")
    rbac.set_user_group(deleter.id, "ro_entry_del")
    doc = _doc(viewer, "只读入口测试稿")
    del_doc = _doc(deleter, "删除权限独立测试稿")
    deleted = _doc(viewer, "已删除只读测试稿")
    deleted.deleted_at = datetime.now()
    deleted.save(update_fields=["deleted_at"])
    rbac.bust_cache()

    client = _client(viewer)
    html = client.get(reverse("docs_list")).content.decode("utf-8")
    assert "data-pv=" not in html
    assert reverse("docs_edit", args=[doc.id]) in html
    assert "只读查看（不可修改）" in html
    assert reverse("docs_history", args=[doc.id]) not in html
    assert reverse("docs_delete", args=[doc.id]) not in html
    assert "?next=" in html

    # 只读页承接 next 返回上下文与记录页透传
    next_path = "/docs/?platform=standard&sort=id&dir=asc"
    page = client.get(
        reverse("docs_edit", args=[doc.id]) + "?" + urlencode({"next": next_path})
    )
    assert page.status_code == 200
    page_html = page.content.decode("utf-8")
    assert 'data-read-only="1"' in page_html
    assert "返回稿件库" in page_html
    assert "platform=standard" in page_html and "sort=id" in page_html
    assert "next=%2Fdocs%2F" in page_html

    history = client.get(
        reverse("docs_history", args=[doc.id]) + "?" + urlencode({"next": next_path})
    )
    assert history.status_code == 200
    history_html = history.content.decode("utf-8")
    assert "返回查看" in history_html
    assert "next=%2Fdocs%2F" in history_html

    # 非法 next 回退稿件库，不产生开放重定向
    unsafe = client.get(
        reverse("docs_edit", args=[doc.id])
        + "?" + urlencode({"next": "https://evil.example/x"})
    )
    assert unsafe.status_code == 200
    assert 'id="docBack" href="/docs/"' in unsafe.content.decode("utf-8")

    # 旧预览接口已立即移除；软删稿件只读页 404
    assert client.get("/docs/%d/preview/" % doc.id).status_code == 404
    assert client.get(reverse("docs_edit", args=[deleted.id])).status_code == 404

    # docs.delete 独立于编辑权：只读+删除账号仍显示删除按钮，主操作仍为只读查看
    deleter_html = _client(deleter).get(reverse("docs_list")).content.decode("utf-8")
    assert reverse("docs_delete", args=[del_doc.id]) in deleter_html
    assert "只读查看（不可修改）" in deleter_html
    assert "data-pv=" not in deleter_html


def test_search_use_only_readonly_and_edit_permission_distinction(db):
    _group("srch_only", "仅检索", {"search.use"})
    _group("srch_edit", "检索可编辑", {"search.use", "docs.edit.own"})
    read_user = OAUser.objects.create(username="__srch_read__")
    rbac.set_user_group(read_user.id, "srch_only")
    edit_user = OAUser.objects.create(username="__srch_edit__")
    rbac.set_user_group(edit_user.id, "srch_edit")
    doc_read = _doc(read_user, "__pytest_srch_readonly__")
    doc_edit = _doc(edit_user, "__pytest_srch_editable__")
    rbac.bust_cache()

    reader_client = _client(read_user)
    html = reader_client.get(
        reverse("doc_search") + "?" + urlencode({"q": "1", "keyword": "pytest_srch_readonly"})
    ).content.decode("utf-8")
    assert "data-pv=" not in html
    assert reverse("docs_edit", args=[doc_read.id]) in html
    assert 'aria-label="只读查看"' in html
    assert 'aria-label="编辑稿件"' not in html
    # 仅 search.use 也可进入只读页与记录页（统一 can_read 口径）
    assert reader_client.get(reverse("docs_edit", args=[doc_read.id])).status_code == 200
    assert reader_client.get(reverse("docs_history", args=[doc_read.id])).status_code == 200

    edit_client = _client(edit_user)
    edit_html = edit_client.get(
        reverse("doc_search") + "?" + urlencode({"q": "1", "keyword": "pytest_srch_editable"})
    ).content.decode("utf-8")
    assert reverse("docs_edit", args=[doc_edit.id]) in edit_html
    assert 'aria-label="编辑稿件"' in edit_html
    assert "data-pv=" not in edit_html
