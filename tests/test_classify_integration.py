"""智能归类集成测试（独立 PG 测试库）。

    pytest -m integration tests/test_classify_integration.py
"""

from __future__ import annotations

from datetime import datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac
from core.auth import populate_session
from core.models import (
    Doc, DocEditTabLock, DocReporter, DocRevision, DocTag, OAUser, Platform, Tag, TagRule,
)

pytestmark = pytest.mark.integration


def _session_client(uid: int, group: str = "admin") -> Client:
    rbac.set_user_group(uid, group)
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


@pytest.fixture
def editor_client(db):
    user = OAUser.objects.create(username="__classify_editor__")
    return _session_client(user.id, "admin")


def _make_doc(title: str, content: str = "", *, doc_type: str = "standard") -> Doc:
    return Doc.objects.create(
        title=title,
        content=content,
        submitted_at=datetime.now(),
        platform_id=doc_type,
        status=0,
        ver=1,
        row_ver=1,
    )


def _tags_of(doc_id: int) -> set[int]:
    return set(DocTag.objects.filter(doc_id=doc_id).values_list("tag_id", flat=True))


def _platform(code: str = "newmedia") -> Platform:
    return Platform.objects.get(pk=code)


def test_edit_page_lock_indicator_lives_in_header(editor_client):
    doc = _make_doc("__lock_indicator__")
    other = OAUser.objects.create(username="__other_editor__")
    DocEditTabLock.objects.create(
        doc=doc, user=other, tab_key="lock-indicator",
        user_name=other.username, hb_time=datetime.now(),
    )
    response = editor_client.get(reverse("docs_edit", args=[doc.id]))
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert 'id="editLockBanner"' in html
    assert "__other_editor__ 正在编辑" in html
    assert 'data-bs-toggle="menu"' in html
    assert 'class="alert theme-warning" id="editLockBanner"' not in html


def test_doc_lock_heartbeat_exposes_latest_version(editor_client):
    doc = _make_doc("__sync_version__")
    editor = OAUser.objects.get(username="__classify_editor__")
    url = reverse("docs_edit_lock", args=[doc.id])
    first = editor_client.get(url, {"act": "hb"})
    assert first.status_code == 200
    state = first.json()["doc"]
    assert state["id"] == doc.id
    assert state["ver"] == int(doc.ver)
    assert state["row_ver"] == int(doc.row_ver)

    new_ver = int(doc.ver) + 1
    new_row = int(doc.row_ver) + 1
    Doc.objects.filter(pk=doc.id).update(
        ver=new_ver, row_ver=new_row,
        modifier_id=editor.id, modtime=datetime.now(),
    )
    DocRevision.objects.create(
        doc_id=doc.id, ver=new_ver, editor_id=editor.id,
        editor_name="__sync_author__", edit_time=datetime.now(),
        diff_html="", content="<p>updated</p>",
    )
    second = editor_client.get(url, {"act": "hb"}).json()["doc"]
    assert second["ver"] == new_ver
    assert second["row_ver"] == new_row
    assert second["changed_by"] == "__sync_author__"

    html = editor_client.get(reverse("docs_edit", args=[doc.id])).content.decode("utf-8")
    assert 'data-doc-ver="%d"' % new_ver in html
    assert 'data-row-ver="%d"' % new_row in html
    assert 'id="draftStatus"' in html and "data-saved-text=" in html


def test_editor_reporter_dialog_filters_inactive_accounts(editor_client):
    editor = OAUser.objects.get(username="__classify_editor__")
    active_user = OAUser.objects.create(username="__rep_active__")
    cold_user = OAUser.objects.create(username="__rep_cold__")
    empty_user = OAUser.objects.create(username="__rep_empty__")
    bound_user = OAUser.objects.create(username="__rep_bound__")

    doc = _make_doc("__reporter_panel__")
    doc.reporter_id = editor.id
    doc.save(update_fields=["reporter_id"])
    DocReporter.objects.create(doc=doc, user=bound_user, score=None)

    now_doc = _make_doc("__rep_active_doc__")
    now_doc.reporter_id = active_user.id
    now_doc.save(update_fields=["reporter_id"])
    old_cold = _make_doc("__rep_cold_doc__")
    old_cold.reporter_id = cold_user.id
    old_cold.submitted_at = datetime(2020, 1, 1, 9, 0)
    old_cold.pool = 1
    old_cold.save(update_fields=["reporter_id", "submitted_at", "pool"])
    bound_cold = _make_doc("__rep_bound_doc__")
    bound_cold.reporter_id = bound_user.id
    bound_cold.submitted_at = datetime(2020, 1, 1, 9, 0)
    bound_cold.pool = 1
    bound_cold.save(update_fields=["reporter_id", "submitted_at", "pool"])

    response = editor_client.get(reverse("docs_edit", args=[doc.id]))
    assert response.status_code == 200
    rows = {row["username"]: row for row in response.context["reporter_users"]}
    assert rows["__rep_active__"]["active"] is True
    assert rows["__rep_bound__"]["active"] is True
    assert rows["__rep_cold__"]["active"] is False
    assert rows["__rep_cold__"]["activity_label"] == "稿件已冷备"
    assert rows["__rep_empty__"]["active"] is False
    assert rows["__rep_empty__"]["activity_label"] == "暂无稿件"
    assert response.context["inactive_reporter_count"] >= 2
    html = response.content.decode("utf-8")
    assert 'id="repShowAll"' in html
    assert 'id="repListHint"' in html
    assert 'aria-label="主记者已自动绑定"' in html
    assert 'class="doc-rep-row d-none"' in html


def test_rules_page_and_rule_crud(editor_client):
    col = Tag.objects.create(name="__classify_col__", kind=3)
    response = editor_client.get(reverse("tag_rules"))
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "智能归类" in html and "新增规则" in html
    assert "填入【专栏名】" in html
    assert "查漏补缺" not in html

    response = editor_client.post(
        reverse("tag_rules"),
        {
            "action": "rule_save",
            "target": "tag:%d" % col.id,
            "keywords": "视频\n新媒体",
            "min_keyword_hits": "1",
            "keyword_scope": "both",
            "keyword_mode": "any",
            "signal_mode": "all",
            "priority": "5",
            "enabled": "1",
            "auto_fill": "1",
        },
    )
    assert response.status_code == 302
    rule = TagRule.objects.get(tag=col)
    assert rule.priority == 5 and rule.auto_fill and rule.enabled

    # 缺少条件时给出提示，不落库
    response = editor_client.post(
        reverse("tag_rules"),
        {"action": "rule_save", "target": "tag:%d" % col.id, "keywords": ""},
    )
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "至少需要填写关键词" in html

    response = editor_client.get(reverse("tag_rules") + "?test=%d" % rule.id)
    assert response.status_code == 200
    assert "规则测试" in response.content.decode("utf-8")

    response = editor_client.post(
        reverse("tag_rules"), {"action": "rule_delete", "id": str(rule.id)}
    )
    assert response.status_code == 302
    assert not TagRule.objects.filter(pk=rule.id).exists()


def test_doc_save_form_cleans_fields_and_guards_empty_title(editor_client):
    before = Doc.objects.count()
    empty = editor_client.post(
        "/docs/save/0/",
        {"DocTitle": "   ", "EditorContent": "<p>无标题</p>"},
    )
    assert empty.status_code == 302 and empty["Location"].endswith("/docs/new/")
    assert Doc.objects.count() == before

    saved = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "  __doc_save_form__  ",
            "EditorContent": "<p>正文</p>",
            "gjdata": "2026-1-2",
            "doctype": "standard",
            "doctypeTouched": "1",
        },
    )
    assert saved.status_code == 302
    doc = Doc.objects.get(title="__doc_save_form__")
    # 播出日期不再由编辑页指定：新建时默认跟随提交时间，忽略旧表单传入的 gjdata
    assert doc.play_at == doc.submitted_at
    assert doc.platform_id == "standard"


def test_doc_save_rejects_soft_deleted_doc(editor_client):
    doc = _make_doc("__deleted_save__")
    Doc.objects.filter(pk=doc.id).update(deleted_at=datetime.now())
    response = editor_client.post(
        "/docs/save/%d/" % doc.id,
        {
            "DocTitle": "改写已删稿",
            "EditorContent": "<p>正文</p>",
            "baseVer": "1",
            "rowVer": "1",
        },
    )
    assert response.status_code == 404
    assert Doc.objects.get(pk=doc.id).title == "__deleted_save__"


def test_healthz_hides_database_name(client, db):
    response = client.get("/healthz")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert "db" not in data


def test_draft_classify_preview_endpoint(editor_client):
    tag = Tag.objects.create(name="__classify_video__", kind=2)
    TagRule.objects.create(
        target_kind="tag", tag=tag, keywords="视频", keyword_scope="both",
        keyword_mode="any", min_keyword_hits=1, enabled=True, auto_fill=True,
    )
    response = editor_client.post(
        "/docs/classify/preview/",
        {"title": "视频新闻", "content": "<p>视频正文</p>"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["suggestions"]["type"]["tag_id"] == tag.id


def test_signature_reporters_detected_and_autofilled(editor_client):
    editor = OAUser.objects.get(username="__classify_editor__")
    zhang = OAUser.objects.create(username="张三")
    li = OAUser.objects.create(username="李四")
    zhangfeng = OAUser.objects.create(username="张三丰")
    wang = OAUser.objects.create(username="王五")

    # 新建稿件：直接扫描标题/正文署名并自动挂接合作记者
    response = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__署名自动挂接__",
            "EditorContent": "<p>记者/张三、李四 联合报道</p>",
            "doctype": "0",
            "status": "0",
        },
    )
    assert response.status_code in (200, 302)
    doc = Doc.objects.filter(title="__署名自动挂接__").order_by("-id").first()
    assert doc is not None
    bound = set(DocReporter.objects.filter(doc_id=doc.id).values_list("user_id", flat=True))
    assert {zhang.id, li.id} <= bound
    assert zhangfeng.id not in bound and wang.id not in bound

    # 长名优先：只出现“张三丰”时不拆出“张三”
    response = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "记者：张三丰",
            "EditorContent": "<p>正文</p>",
            "doctype": "0",
            "status": "0",
        },
    )
    assert response.status_code in (200, 302)
    long_doc = Doc.objects.filter(title="记者：张三丰").order_by("-id").first()
    long_bound = set(
        DocReporter.objects.filter(doc_id=long_doc.id).values_list("user_id", flat=True)
    )
    assert zhangfeng.id in long_bound and zhang.id not in long_bound

    # 编辑旧稿：保留手动合作记者，并追加署名中新识别出的记者
    old_doc = _make_doc("__署名旧稿__", "<p>旧正文</p>")
    old_doc.reporter_id = editor.id
    old_doc.save(update_fields=["reporter_id"])
    DocReporter.objects.create(doc=old_doc, user=editor, score=None)
    DocReporter.objects.create(doc=old_doc, user=li, score=None)
    response = editor_client.post(
        "/docs/save/%d/" % old_doc.id,
        {
            "DocTitle": "__署名旧稿__",
            "EditorContent": "<p>本台记者 张三 报道</p>",
            "doctype": "0",
            "status": "0",
            "baseVer": str(old_doc.ver),
            "rowVer": str(old_doc.row_ver),
            "repListCur": "%d,%d" % (editor.id, li.id),
        },
    )
    assert response.status_code in (200, 302)
    old_bound = set(
        DocReporter.objects.filter(doc_id=old_doc.id).values_list("user_id", flat=True)
    )
    assert {zhang.id, li.id} <= old_bound
    assert editor.id not in old_bound, "自动改派主记者后，旧登录账号不应残留为合作记者"

    # 编辑页显式移除的识别结果（repAutoIgnore）不在本次保存中自动补回
    response = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__署名忽略__",
            "EditorContent": "<p>记者/张三</p>",
            "doctype": "0",
            "status": "0",
            "repListCur": str(editor.id),
            "repAutoIgnore": str(zhang.id),
        },
    )
    assert response.status_code in (200, 302)
    ignored = Doc.objects.filter(title="__署名忽略__").order_by("-id").first()
    ignored_bound = set(
        DocReporter.objects.filter(doc_id=ignored.id).values_list("user_id", flat=True)
    )
    assert zhang.id not in ignored_bound


def test_edit_page_and_preview_expose_reporter_suggestions(editor_client):
    editor = OAUser.objects.get(username="__classify_editor__")
    zhang = OAUser.objects.create(username="张三")
    li = OAUser.objects.create(username="李四")
    doc = _make_doc("记者/张三", "<p>本台记者 张三 现场报道</p>")
    doc.reporter_id = editor.id
    doc.save(update_fields=["reporter_id"])

    page = editor_client.get(reverse("docs_edit", args=[doc.id]))
    assert page.status_code == 200
    suggestions = page.context["classify_data"]["reporters"]
    assert [item["id"] for item in suggestions] == [zhang.id]
    assert suggestions[0]["sources"] == ["标题", "正文"]
    assert page.context["rep_data"]["detected"] == [zhang.id]
    html = page.content.decode("utf-8")
    assert 'name="repAutoIgnore"' in html
    assert 'name="mainReporterTouched"' in html
    assert page.context["classify_data"]["main_reporter"]["id"] == zhang.id

    preview = editor_client.post(
        "/docs/classify/preview/",
        {"title": "普通标题", "content": "<p>记者：李四</p>"},
    )
    assert preview.status_code == 200
    payload = preview.json()["suggestions"]
    assert [item["id"] for item in payload["reporters"]] == [li.id]
    assert payload["main_reporter"]["id"] == li.id

    preview_other_main = editor_client.post(
        "/docs/classify/preview/",
        {"title": "普通标题", "content": "<p>记者：李四</p>", "main": str(li.id)},
    )
    assert preview_other_main.json()["suggestions"]["main_reporter"] is None


def test_signature_main_reporter_auto_switch_for_proxy_submission(editor_client):
    editor = OAUser.objects.get(username="__classify_editor__")
    zhang = OAUser.objects.create(username="张三")
    li = OAUser.objects.create(username="李四")
    wang = OAUser.objects.create(username="王五")

    # 编辑代交：默认主记者仍是登录账号，且本人未出现在署名中 → 自动改派第一位署名人为张三，
    # 其余署名人挂为合作记者；登录账号不在署名中，不保留为合作记者。
    response = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__代交自动主记者__",
            "EditorContent": "<p>记者/张三、李四</p>",
            "doctype": "0",
            "status": "0",
            "repListCur": str(editor.id),
            "mainReporter": str(editor.id),
            "mainReporterTouched": "0",
        },
    )
    assert response.status_code in (200, 302)
    doc = Doc.objects.filter(title="__代交自动主记者__").order_by("-id").first()
    assert doc.reporter_id == zhang.id
    bound = set(DocReporter.objects.filter(doc_id=doc.id).values_list("user_id", flat=True))
    assert {zhang.id, li.id} <= bound
    assert editor.id not in bound, "登录账号不在署名匹配中，不应成为合作记者"

    # 编辑手动改派过主记者 → 不再自动覆盖
    response = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__手动改派优先__",
            "EditorContent": "<p>记者/张三</p>",
            "doctype": "0",
            "status": "0",
            "repListCur": str(wang.id),
            "mainReporter": str(wang.id),
            "mainReporterTouched": "1",
        },
    )
    assert response.status_code in (200, 302)
    manual_doc = Doc.objects.filter(title="__手动改派优先__").order_by("-id").first()
    assert manual_doc.reporter_id == wang.id
    manual_bound = set(
        DocReporter.objects.filter(doc_id=manual_doc.id).values_list("user_id", flat=True)
    )
    assert {wang.id, zhang.id} <= manual_bound

    # 本人也在署名中 → 不自动改派，仍挂合作记者
    response = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__本人署名不自动改派__",
            "EditorContent": "<p>记者/__classify_editor__、张三</p>",
            "doctype": "0",
            "status": "0",
            "repListCur": str(editor.id),
            "mainReporter": str(editor.id),
            "mainReporterTouched": "0",
        },
    )
    assert response.status_code in (200, 302)
    signed_doc = Doc.objects.filter(title="__本人署名不自动改派__").order_by("-id").first()
    assert signed_doc.reporter_id == editor.id

    # 普通记者代交且本身不是编辑：同样按署名自动调整主记者
    proxy = OAUser.objects.create(username="__proxy_reporter__")
    proxy_client = _session_client(proxy.id, "reporter")
    response = proxy_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__记者代交自动主记者__",
            "EditorContent": "<p>记者/张三</p>",
            "doctype": "0",
            "status": "0",
            "repListCur": str(proxy.id),
            "mainReporter": str(proxy.id),
            "mainReporterTouched": "0",
        },
    )
    assert response.status_code in (200, 302)
    proxy_doc = Doc.objects.filter(title="__记者代交自动主记者__").order_by("-id").first()
    assert proxy_doc.reporter_id == zhang.id
    proxy_bound = set(
        DocReporter.objects.filter(doc_id=proxy_doc.id).values_list("user_id", flat=True)
    )
    assert zhang.id in proxy_bound
    assert proxy.id not in proxy_bound, "代交记者不在署名中，不应挂为合作记者"


def test_edit_page_autofill_and_platform_default(editor_client):
    type_tag = Tag.objects.create(name="__classify_type__", kind=2)
    col_tag = Tag.objects.create(name="__classify_interview__", kind=3)
    TagRule.objects.create(
        target_kind="platform", platform=_platform("newmedia"), keywords="视频",
        keyword_scope="title", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True, priority=10,
    )
    TagRule.objects.create(
        target_kind="tag", tag=type_tag, keywords="视频",
        keyword_scope="both", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True, priority=10,
    )
    TagRule.objects.create(
        target_kind="tag", tag=col_tag, min_sync=1, signal_mode="all",
        enabled=True, auto_fill=True, priority=10,
    )

    response = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__classify_视频_doc__",
            "EditorContent": "<p>【同期声】现场采访内容</p>",
            "doctype": "0",
            "status": "0",
        },
    )
    assert response.status_code in (200, 302)
    doc = Doc.objects.filter(title="__classify_视频_doc__").order_by("-id").first()
    assert doc is not None
    assert doc.platform_id == "newmedia", "标题含视频关键词应自动补齐新媒平台"
    assert _tags_of(doc.id) == {type_tag.id, col_tag.id}

    # 无命中时平台默认标准，且不挂任何标签
    response = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__classify_plain_doc__",
            "EditorContent": "<p>普通正文</p>",
            "doctype": "0",
            "status": "0",
        },
    )
    assert response.status_code in (200, 302)
    plain = Doc.objects.filter(title="__classify_plain_doc__").order_by("-id").first()
    assert plain is not None and plain.platform_id == "standard"
    assert _tags_of(plain.id) == set()

    # 编辑已手动选择平台时不覆盖
    response = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__classify_video_manual__",
            "EditorContent": "<p>视频正文</p>",
            "doctype": "0",
            "doctypeTouched": "1",
            "status": "0",
        },
    )
    manual = Doc.objects.filter(title="__classify_video_manual__").order_by("-id").first()
    assert manual is not None and manual.platform_id == "standard"


def test_batch_classify_preview_and_apply(editor_client):
    old_type = Tag.objects.create(name="__classify_old_type__", kind=2)
    new_type = Tag.objects.create(name="__classify_new_type__", kind=2)
    col = Tag.objects.create(name="__classify_col_batch__", kind=3)
    TagRule.objects.create(
        target_kind="platform", platform=_platform("newmedia"), keywords="视频",
        keyword_scope="both", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True,
    )
    TagRule.objects.create(
        target_kind="tag", tag=new_type, keywords="视频",
        keyword_scope="both", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True,
    )
    TagRule.objects.create(
        target_kind="tag", tag=col, keywords="视频",
        keyword_scope="both", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True,
    )
    doc = _make_doc("__classify_批量视频__", "<p>视频正文</p>")
    DocTag.objects.create(doc_id=doc.id, tag_id=old_type.id)

    preview = editor_client.get(
        reverse("docs_batch_classify_preview"), {"ids": str(doc.id)}
    )
    assert preview.status_code == 200
    data = preview.json()
    assert data["ok"] is True
    row = data["rows"][0]
    assert row["platform"]["suggested"]["code"] == "newmedia"
    assert row["platform"]["suggested"]["value"] == "newmedia"
    assert row["type"]["suggested"]["tag_id"] == new_type.id
    assert row["columns"]["suggested"][0]["tag_id"] == col.id

    response = editor_client.post(
        reverse("docs_batch_classify_apply"),
        {
            "ids": str(doc.id),
            "apply_platform": "1",
            "apply_type": "1",
            "apply_columns": "1",
            "next": "/docs/",
        },
    )
    assert response.status_code == 302
    doc.refresh_from_db()
    assert doc.platform_id == "newmedia"
    assert _tags_of(doc.id) == {new_type.id, col.id}


def test_batch_forms_validate_ids_and_next(editor_client):
    bad = editor_client.get(reverse("docs_batch_classify_preview"))
    assert bad.status_code == 400 and bad.json()["msg"] == "请先勾选稿件"

    too_many = editor_client.get(
        reverse("docs_batch_classify_preview"),
        {"ids": ",".join(str(i) for i in range(1, 102))},
    )
    assert too_many.status_code == 400
    assert too_many.json()["msg"] == "一次最多处理 100 篇，请缩小选择范围"

    doc = _make_doc("__classify_next_guard__")
    col = Tag.objects.create(name="__classify_next_col__", kind=3)
    response = editor_client.post(
        reverse("docs_batch_tag"),
        {"ids": str(doc.id), "tagid": str(col.id), "next": "https://evil.example/"},
    )
    assert response.status_code == 302
    assert response["Location"] == "/docs/?tagged=1"
    assert _tags_of(doc.id) == {col.id}


def test_manual_batch_platform_and_tag(editor_client):
    doc = _make_doc("__classify_manual__")
    col = Tag.objects.create(name="__classify_manual_col__", kind=3)
    response = editor_client.post(
        reverse("docs_batch_tag"),
        {"ids": str(doc.id), "platform": "newmedia", "tagid": str(col.id), "next": "/docs/"},
    )
    assert response.status_code == 302
    doc.refresh_from_db()
    assert doc.platform_id == "newmedia"
    assert _tags_of(doc.id) == {col.id}


def test_existing_doc_platform_autofill_and_keep(editor_client):
    type_tag = Tag.objects.create(name="__classify_exist_type__", kind=2)
    TagRule.objects.create(
        target_kind="platform", platform=_platform("newmedia"), keywords="视频",
        keyword_scope="title", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True, priority=10,
    )
    TagRule.objects.create(
        target_kind="tag", tag=type_tag, keywords="视频",
        keyword_scope="both", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True, priority=10,
    )
    doc = _make_doc("__classify_旧稿视频__", "<p>视频正文</p>", doc_type="standard")
    response = editor_client.post(
        "/docs/save/%d/" % doc.id,
        {
            "DocTitle": "__classify_旧稿视频__",
            "EditorContent": "<p>视频正文</p>",
            "doctype": "0",
            "status": "0",
            "baseVer": str(doc.ver),
            "rowVer": str(doc.row_ver),
        },
    )
    assert response.status_code in (200, 302)
    doc.refresh_from_db()
    assert doc.platform_id == "newmedia"
    assert _tags_of(doc.id) == {type_tag.id}

    # 已是非标准平台明显不是默认值：即使无规则命中也不被改回标准
    keep = _make_doc("__classify_keep_newmedia__", "<p>正文</p>", doc_type="newmedia")
    response = editor_client.post(
        "/docs/save/%d/" % keep.id,
        {
            "DocTitle": "__classify_keep_newmedia__",
            "EditorContent": "<p>正文</p>",
            "doctype": "1",
            "status": "0",
            "baseVer": str(keep.ver),
            "rowVer": str(keep.row_ver),
        },
    )
    assert response.status_code in (200, 302)
    keep.refresh_from_db()
    assert keep.platform_id == "newmedia"


def test_rules_scan_preview_and_apply(editor_client):
    type_tag = Tag.objects.create(name="__classify_scan_type__", kind=2)
    TagRule.objects.create(
        target_kind="platform", platform=_platform("newmedia"), keywords="视频",
        keyword_scope="title", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True, priority=10,
    )
    TagRule.objects.create(
        target_kind="tag", tag=type_tag, keywords="视频",
        keyword_scope="both", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True, priority=10,
    )
    doc = _make_doc("__classify_扫描视频__", "<p>视频正文</p>", doc_type="standard")
    response = editor_client.get(
        reverse("tag_rules"),
        {
            "action": "scan_preview",
            "apply_platform": "1",
            "apply_type": "1",
            "apply_columns": "1",
            "fill_type_only": "1",
        },
    )
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "涉及变更" in html
    response = editor_client.post(
        reverse("tag_rules"),
        {
            "action": "scan_apply",
            "apply_platform": "1",
            "apply_type": "1",
            "apply_columns": "1",
            "fill_type_only": "1",
        },
    )
    assert response.status_code == 302
    doc.refresh_from_db()
    assert doc.platform_id == "newmedia"
    assert _tags_of(doc.id) == {type_tag.id}


def test_batch_ui_and_edit_ui_render(editor_client):
    doc = _make_doc("__classify_render__")
    page = editor_client.get(reverse("docs_list"))
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert 'id="classifyModal"' in html and 'id="boClassify"' in html
    search = editor_client.get(reverse("doc_search"), {"q": "1", "keyword": "classify"})
    assert search.status_code == 200
    assert 'id="classifyModal"' in search.content.decode("utf-8")
    edit = editor_client.get(reverse("docs_edit", args=[doc.id]))
    assert edit.status_code == 200
    edit_html = edit.content.decode("utf-8")
    assert 'id="classifyBox"' in edit_html and 'name="doctypeTouched"' in edit_html
    assert 'id="tagPickerModal"' in edit_html and 'id="repPickerModal"' in edit_html
    assert 'id="mainPick"' not in edit_html
    assert 'id="repRows"' in edit_html
    assert "填入【专栏名】" in editor_client.get(reverse("tag_rules")).content.decode("utf-8")
