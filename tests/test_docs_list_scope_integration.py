"""记者可阅读他稿但稿件列表默认只看本人，并用范围筛选器切换。

同时验证扩展/API 能按可阅读范围读取稿件，以及列表筛选控件统一收进筛选对话框。
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac, scope as doc_scope
from core.api.auth import create_token
from core.auth import populate_session
from core.models import Doc, OAUser

pytestmark = pytest.mark.integration


def _client(uid: int) -> Client:
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _user(username: str, group: str) -> OAUser:
    user = OAUser.objects.create(username=username)
    rbac.set_user_group(user.id, group)
    return user


def _doc(reporter: OAUser, title: str) -> Doc:
    return Doc.objects.create(
        title=title, content="<p>%s</p>" % title, reporter=reporter,
        platform_id="standard", status=1, ver=1, submitted_at=datetime.now(),
    )


def test_reporter_default_read_scope_list_default_own_and_scope_filter(db):
    me = _user("sco_me", "reporter")
    peer = _user("sco_peer", "reporter")
    outsider = _user("sco_outsider", "admin")
    own_doc = _doc(me, "范围测试-本人稿")
    peer_doc = _doc(peer, "范围测试-同组稿")
    outsider_doc = _doc(outsider, "范围测试-他组稿")
    rbac.bust_cache()

    # 内置记者组默认已获得可阅读他稿范围（列表默认另由 default_list_scope 控制）
    reporter_perms = rbac.group_spec("reporter", force=True)["perms"]
    assert {"search.scope.group", "search.scope.all"} <= reporter_perms
    assert doc_scope.scope_of(me) == doc_scope.SCOPE_ALL
    assert doc_scope.default_list_scope(me) == doc_scope.SCOPE_OWN

    client = _client(me.id)
    default = client.get(reverse("docs_list"))
    assert default.status_code == 200
    default_html = default.content.decode("utf-8")
    assert "范围测试-本人稿" in default_html
    assert "范围测试-同组稿" not in default_html
    assert "范围测试-他组稿" not in default_html
    assert default.context["list_scope"] == "own"
    assert [item["key"] for item in default.context["list_scope_choices"]] == [
        "own", "group", "all",
    ]
    # 范围快捷筛选 + 统一筛选入口都在（默认只看本人也能一键切换）
    assert 'name="scope" value="all"' in default_html
    assert 'data-bs-target="#docFilterModal"' in default_html

    group_html = client.get(reverse("docs_list"), {"scope": "group"}).content.decode("utf-8")
    assert "范围测试-本人稿" in group_html
    assert "范围测试-同组稿" in group_html
    assert "范围测试-他组稿" not in group_html
    assert "范围：本组稿件" in group_html

    all_resp = client.get(reverse("docs_list"), {"scope": "all"})
    all_html = all_resp.content.decode("utf-8")
    assert "范围测试-本人稿" in all_html
    assert "范围测试-同组稿" in all_html
    assert "范围测试-他组稿" in all_html
    assert "范围：全部稿件" in all_html
    assert "只读查看（不可修改）" in all_html
    assert all_resp.context["list_scope"] == "all"
    assert reverse("docs_edit", args=[outsider_doc.id]) in all_html
    # 他稿可只读查看但不可编辑
    readonly_page = client.get(reverse("docs_edit", args=[outsider_doc.id]))
    assert readonly_page.status_code == 200
    assert 'data-read-only="1"' in readonly_page.content.decode("utf-8")

    # 扩展/API 个人凭据按可阅读范围读取全部稿件，无需切换编辑账号
    raw, _token = create_token("范围扩展只读", ["docs.read"], kind="pat", user_id=me.id)
    api = Client(HTTP_HOST="localhost")
    api.defaults["HTTP_AUTHORIZATION"] = "Bearer " + raw
    payload = json.loads(api.get("/api/v1/docs").content.decode("utf-8"))
    ids = {item["id"] for item in payload["data"]["items"]}
    assert {own_doc.id, peer_doc.id, outsider_doc.id} <= ids


def test_list_scope_cannot_exceed_readable_scope_and_empty_state_keeps_filter(db):
    _group_key = "sco_viewer"
    rbac.save_group(_group_key, "只读仅本人", {"docs.view"})
    viewer = _user("sco_viewer_user", _group_key)
    admin = _user("sco_admin2", "admin")
    _doc(admin, "范围测试-管理员稿")
    rbac.bust_cache()

    viewer_client = _client(viewer.id)
    page = viewer_client.get(reverse("docs_list"), {"scope": "all"})
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "范围测试-管理员稿" not in html
    assert page.context["list_scope"] == "own"
    assert [item["key"] for item in page.context["list_scope_choices"]] == ["own"]
    # 单一只读范围不显示范围快捷筛选，但统一筛选/排序仍可用
    assert 'name="scope"' not in html
    assert 'data-bs-target="#docFilterModal"' in html
    assert 'id="docFilterModal"' in html
    for field in ('name="reporter"', 'name="pool"', 'name="platform"',
                  'name="status"', 'name="sort"', 'name="dir"'):
        assert field in html
    assert 'aria-label="平台筛选"' in html and 'aria-label="状态筛选"' in html

    # 记者没有本人稿件时，空态仍保留范围/筛选入口，可切到全部查看他稿
    empty_reporter = _user("sco_empty", "reporter")
    rbac.bust_cache()
    empty_client = _client(empty_reporter.id)
    empty = empty_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "没有符合筛选条件的稿件" not in empty
    assert "默认仅显示本人稿件" in empty
    assert 'data-bs-target="#docFilterModal"' in empty
    assert 'name="scope" value="all"' in empty
    switched = empty_client.get(reverse("docs_list"), {"scope": "all"}).content.decode("utf-8")
    assert "范围测试-管理员稿" in switched


def test_editor_defaults_to_all_and_filter_summary_is_clean(db):
    editor = _user("sco_editor", "editor")
    reporter = _user("sco_rep2", "reporter")
    own_doc = _doc(editor, "范围测试-编辑本人稿")
    other_doc = _doc(reporter, "范围测试-编辑看他稿")
    rbac.bust_cache()
    client = _client(editor.id)

    default_html = client.get(reverse("docs_list")).content.decode("utf-8")
    assert "范围测试-编辑本人稿" in default_html
    assert "范围测试-编辑看他稿" in default_html

    own_html = client.get(reverse("docs_list"), {"scope": "own"}).content.decode("utf-8")
    assert "范围测试-编辑本人稿" in own_html
    assert "范围测试-编辑看他稿" not in own_html
    assert "范围：我的稿件" in own_html

    # 筛选摘要按实际提交条件生成，不再在只选记者时误报“范围：按站点开关”
    filtered = client.get(reverse("docs_list"), {
        "reporter": str(reporter.id),
    }).content.decode("utf-8")
    assert "范围测试-编辑看他稿" in filtered
    assert "记者：sco_rep2" in filtered
    assert "按站点开关" not in filtered

    combined = client.get(reverse("docs_list"), {
        "scope": "all", "platform": "standard", "status": "1",
        "reporter": str(reporter.id), "pool": "all", "sort": "submit", "dir": "asc",
    }).content.decode("utf-8")
    for expected in (
        "范围：全部稿件", "记者：sco_rep2", "状态：已通过", "存储池：热区 + 冷备",
    ):
        assert expected in combined
    assert 'name="scope" value="all"' in combined
    assert own_doc.id and other_doc.id


def test_newdoc_poll_returns_latest_summary_and_list_notice(db):
    editor = _user("sco_newdoc_editor", "editor")
    reporter = _user("sco_newdoc_rep", "reporter")
    first = _doc(reporter, "新稿轮询-第一篇")
    second = _doc(reporter, "新稿轮询-第二篇")
    rbac.bust_cache()
    client = _client(editor.id)

    html = client.get(reverse("docs_list")).content.decode("utf-8")
    assert 'id="newdocNotice"' in html
    assert 'data-list-url="%s"' % reverse("docs_list") in html
    assert "data-newdoc-icon" in html

    payload = client.get(reverse("docs_new_check"), {"since": first.id}).json()
    assert payload["ok"] is True
    assert payload["cnt"] == 1
    assert payload["maxId"] == second.id
    assert payload["latest"]["id"] == second.id
    assert payload["latest"]["title"] == "新稿轮询-第二篇"
    assert payload["latest"]["reporter"] == "sco_newdoc_rep"
    assert payload["latest"]["time"]

    empty = client.get(reverse("docs_new_check"), {"since": second.id}).json()
    assert empty["cnt"] == 0
    assert empty["latest"] is None

    rep_client = _client(reporter.id)
    assert rep_client.get(
        reverse("docs_new_check"), {"since": 0}
    ).json()["cnt"] == 0
