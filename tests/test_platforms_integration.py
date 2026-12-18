"""平台标签扩展集成测试（独立 PG 测试库）。

    pytest -m integration tests/test_platforms_integration.py
"""

from __future__ import annotations

from datetime import datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac
from core.api.auth import create_token
from core.auth import populate_session
from core.docform_common import _doc_values
from core.docs_export import _doc_tokens
from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import (
    Doc, DocReporter, OAUser, Platform, Tag, TagRule,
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
    user = OAUser.objects.create(username="__platform_editor__")
    return _session_client(user.id, "admin")


def _make_doc(title: str, content: str = "", *, doc_type: str = "standard",
              docdata: datetime | None = None) -> Doc:
    return Doc.objects.create(
        title=title,
        content=content,
        submitted_at=docdata or datetime.now(),
        platform_id=doc_type,
        status=1,
        ver=1,
        row_ver=1,
    )


def _add_platform(client: Client, code: str, name: str, **extra) -> Platform:
    payload = {
        "code": code,
        "name": name,
        "color": "#D4EFDF",
        "icon": "bi-megaphone",
        "sortno": "6",
        "enabled": "1",
        "doctype_label": "",
    }
    payload.update(extra)
    response = client.post(reverse("tag_platform_add"), payload)
    assert response.status_code == 302
    return Platform.objects.get(pk=code)


def test_platform_seed_and_crud_views(editor_client):
    standard = Platform.objects.get(pk="standard")
    assert standard.is_default and standard.scorable
    assert standard.doctype_label == "标准稿件"
    newmedia = Platform.objects.get(pk="newmedia")
    assert not newmedia.scorable
    assert newmedia.doctype_label == "新媒体稿件"

    maint = editor_client.get(reverse("tag_maint"))
    assert maint.status_code == 200
    html = maint.content.decode("utf-8")
    assert "平台标签" in html and "新增平台" in html
    assert "standard" in html and "newmedia" in html

    platform = _add_platform(
        editor_client, "wechat", "微信", doctype_label="微信稿件", scorable="1",
    )
    assert platform.doctype_label == "微信稿件"
    assert platform.scorable and platform.enabled

    dup = editor_client.post(
        reverse("tag_platform_add"),
        {"code": "wechat", "name": "重复", "enabled": "1"},
    )
    assert dup.status_code == 302 and "err=p_dup" in dup["Location"]
    bad = editor_client.post(
        reverse("tag_platform_add"),
        {"code": "WeChat!", "name": "非法", "enabled": "1"},
    )
    assert bad.status_code == 302 and "err=p_code" in bad["Location"]

    saved = editor_client.post(
        reverse("tag_platform_save", args=["wechat"]),
        {
            "name": "微信矩阵",
            "color": "#FADBD8",
            "icon": "bi-phone",
            "sortno": "4",
            "enabled": "1",
            "doctype_label": "微信推送稿",
            "scorable": "1",
        },
    )
    assert saved.status_code == 302
    platform.refresh_from_db()
    assert platform.name == "微信矩阵"
    assert platform.doctype_label == "微信推送稿"
    assert platform.icon == "bi-phone"

    rule_resp = editor_client.post(
        reverse("tag_rules"),
        {
            "action": "rule_save",
            "target": "platform:wechat",
            "keywords": "微信",
            "min_keyword_hits": "1",
            "keyword_scope": "title",
            "keyword_mode": "any",
            "signal_mode": "all",
            "priority": "10",
            "enabled": "1",
            "auto_fill": "1",
        },
    )
    assert rule_resp.status_code == 302
    rule = TagRule.objects.get(target_kind="platform")
    assert rule.platform_id == "wechat"
    rules_html = editor_client.get(reverse("tag_rules")).content.decode("utf-8")
    assert "平台：微信矩阵" in rules_html

    edit_html = editor_client.get(reverse("tag_rules") + "?edit=%d" % rule.id)
    assert edit_html.status_code == 200
    assert 'value="wechat" selected' in edit_html.content.decode("utf-8")

    new_html = editor_client.get(reverse("docs_new")).content.decode("utf-8")
    assert 'value="wechat"' in new_html
    assert 'id="docTypeVal" value="standard"' in new_html

    # 编辑页保存平台编码；列表/检索均可按平台编码筛选
    save = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__平台_微信头条__",
            "EditorContent": "<p>微信正文</p>",
            "doctype": "wechat",
            "doctypeTouched": "1",
            "status": "0",
        },
    )
    assert save.status_code in (200, 302)
    doc = Doc.objects.get(title="__平台_微信头条__")
    assert doc.platform_id == "wechat"
    assert doc.platform.code == "wechat"
    other = _make_doc("__平台_标准参考__", "<p>标准正文</p>", doc_type="standard")

    doc_edit = editor_client.get(reverse("docs_edit", args=[doc.id]))
    assert doc_edit.status_code == 200
    edit_src = doc_edit.content.decode("utf-8")
    assert 'value="wechat"' in edit_src and "checked" in edit_src
    assert 'id="docTypeVal" value="wechat"' in edit_src

    listed = editor_client.get(reverse("docs_list"), {"platform": "wechat"})
    list_html = listed.content.decode("utf-8")
    assert "__平台_微信头条__" in list_html
    assert "__平台_标准参考__" not in list_html
    legacy_filter = editor_client.get(reverse("docs_list"), {"type": "standard"})
    legacy_html = legacy_filter.content.decode("utf-8")
    assert "__平台_标准参考__" in legacy_html
    assert "__平台_微信头条__" not in legacy_html

    searched = editor_client.get(
        reverse("doc_search"), {"q": "1", "platform": "wechat"}
    )
    search_html = searched.content.decode("utf-8")
    assert "__平台_微信头条__" in search_html
    assert "__平台_标准参考__" not in search_html

    # 新稿自动补齐：按规则推导到自定义平台
    auto = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__平台_微信自动__",
            "EditorContent": "<p>正文</p>",
            "doctype": "",
            "status": "0",
        },
    )
    assert auto.status_code in (200, 302)
    auto_doc = Doc.objects.get(title="__平台_微信自动__")
    assert auto_doc.platform_id == "wechat"

    # 批量手工指定平台与批量归类预览/应用
    manual_target = _make_doc("__平台_批量手工__")
    manual = editor_client.post(
        reverse("docs_batch_tag"),
        {"ids": str(manual_target.id), "platform": "wechat", "next": "/docs/"},
    )
    assert manual.status_code == 302
    manual_target.refresh_from_db()
    assert manual_target.platform_id == "wechat"

    preview_target = _make_doc("__平台_微信批量预览__")
    preview = editor_client.get(
        reverse("docs_batch_classify_preview"),
        {"ids": str(preview_target.id)},
    )
    row = preview.json()["rows"][0]
    assert row["platform"]["current_code"] == "standard"
    assert row["platform"]["suggested"]["code"] == "wechat"
    applied = editor_client.post(
        reverse("docs_batch_classify_apply"),
        {
            "ids": str(preview_target.id),
            "apply_platform": "1",
            "apply_type": "1",
            "apply_columns": "1",
            "next": "/docs/",
        },
    )
    assert applied.status_code == 302
    preview_target.refresh_from_db()
    assert preview_target.platform_id == "wechat"
    assert other.platform_id == "standard"


def test_platform_delete_disable_migrate_guards(editor_client):
    default_delete = editor_client.post(
        reverse("tag_platform_delete", args=["standard"])
    )
    assert default_delete.status_code == 302
    assert "err=p_default_delete" in default_delete["Location"]
    default_toggle = editor_client.post(
        reverse("tag_platform_toggle", args=["standard"])
    )
    assert "err=p_default_disable" in default_toggle["Location"]
    need_default = editor_client.post(
        reverse("tag_platform_save", args=["standard"]),
        {
            "name": "标准", "color": "#D6EAF8", "icon": "bi-tv",
            "sortno": "0", "enabled": "1", "scorable": "1",
            "doctype_label": "标准稿件",
        },
    )
    assert "err=p_default_need" in need_default["Location"]

    _add_platform(editor_client, "temp1", "临时一")
    _add_platform(editor_client, "temp2", "临时二")
    migrated_doc = _make_doc("__平台_待迁移__", doc_type="temp1")
    TagRule.objects.create(
        target_kind="platform", platform=Platform.objects.get(pk="temp1"),
        keywords="待迁移",
    )

    rejected = editor_client.post(
        reverse("tag_platform_delete", args=["temp1"])
    )
    assert "err=p_has_docs" in rejected["Location"]
    assert Platform.objects.filter(pk="temp1").exists()

    toggled = editor_client.post(reverse("tag_platform_toggle", args=["temp1"]))
    assert toggled.status_code == 302
    assert not Platform.objects.get(pk="temp1").enabled

    # 停用平台不参与归类建议
    rule = TagRule.objects.get(platform_id="temp1")
    from core import doc_classify

    sug = doc_classify.suggest_document(
        "__平台_待迁移__", "", list(TagRule.objects.select_related("platform")),
    )
    assert sug["platform"] is None

    migrated = editor_client.post(
        reverse("tag_platform_migrate", args=["temp1"]),
        {"target": "temp2"},
    )
    assert migrated.status_code == 302
    assert "fixed=p_migrated" in migrated["Location"]
    assert "count=1" in migrated["Location"]
    migrated_doc.refresh_from_db()
    assert migrated_doc.platform_id == "temp2"
    assert not Platform.objects.filter(pk="temp1").exists()
    assert not TagRule.objects.filter(pk=rule.id).exists()

    # 空平台可直接删除
    _add_platform(editor_client, "temp3", "临时三")
    deleted = editor_client.post(reverse("tag_platform_delete", args=["temp3"]))
    assert deleted.status_code == 302
    assert not Platform.objects.filter(pk="temp3").exists()

    # 切换默认平台：新稿默认改用新默认平台
    switch = editor_client.post(
        reverse("tag_platform_save", args=["newmedia"]),
        {
            "name": "新媒", "color": "#FCF3CF", "icon": "bi-phone",
            "sortno": "1", "enabled": "1", "is_default": "1",
            "doctype_label": "新媒体稿件",
        },
    )
    assert switch.status_code == 302
    assert Platform.objects.get(pk="newmedia").is_default
    assert not Platform.objects.get(pk="standard").is_default

    new_html = editor_client.get(reverse("docs_new")).content.decode("utf-8")
    assert 'value="newmedia"' in new_html
    assert 'id="docTypeVal" value="newmedia"' in new_html
    saved = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "__平台_默认新媒__",
            "EditorContent": "<p>正文</p>",
            "doctype": "",
            "status": "0",
        },
    )
    assert saved.status_code in (200, 302)
    default_doc = Doc.objects.get(title="__平台_默认新媒__")
    assert default_doc.platform_id == "newmedia"


def test_platform_scoring_output_labels_and_api(editor_client):
    platform = _add_platform(
        editor_client, "wechat", "微信", doctype_label="微信稿件", scorable="1",
    )
    reporter = OAUser.objects.create(username="__plat_wechat_rep")
    wechat_doc = _make_doc(
        "__平台_微信计分稿__", "<p>微信正文</p>",
        doc_type=platform.code, docdata=datetime(2026, 11, 10, 9, 0),
    )
    newmedia_doc = _make_doc(
        "__平台_新媒不计分__", "<p>新媒正文</p>",
        doc_type="newmedia", docdata=datetime(2026, 11, 10, 9, 0),
    )
    DocReporter.objects.create(doc_id=wechat_doc.id, user_id=reporter.id, score=None)
    DocReporter.objects.create(doc_id=newmedia_doc.id, user_id=reporter.id, score=None)

    score_page = editor_client.get(reverse("scores"), {"m": "2026-11"})
    assert score_page.status_code == 200
    score_html = score_page.content.decode("utf-8")
    assert "__平台_微信计分稿__" in score_html
    assert "__平台_新媒不计分__" not in score_html
    assert "微信" in score_html

    save = editor_client.post(
        reverse("scores_save"),
        {
            "m": "2026-11",
            "pairs": "%d_%d" % (wechat_doc.id, reporter.id),
            "s_%d_%d" % (wechat_doc.id, reporter.id): "6",
        },
    )
    assert save.status_code == 302
    assert "saved=1" in save["Location"]

    # 输出标签与类型令牌可独立配置
    tokens = _doc_tokens(wechat_doc, {})
    assert tokens["{doctype}"] == "微信稿件"
    assert tokens["{type}"] == "微信"
    values = _doc_values(wechat_doc, "{platform}{type}", with_content=False)
    assert values["doctype"] == "微信稿件"
    assert values["title"].startswith("【微信】")

    proof = editor_client.get(
        reverse("docform_proof_data"), {"ids": str(wechat_doc.id)}
    )
    assert proof.status_code == 200
    proof_data = proof.json()
    assert proof_data["rows"][0]["platform"] == "wechat"
    assert proof_data["rows"][0]["doctype_label"] == "微信稿件"
    assert any(item["code"] == "wechat" for item in proof_data["platforms"])

    # 对外 API 使用平台对象与平台编码筛选
    raw, _token = create_token("平台测试", ["docs.read", "docs.text"])
    api = Client(HTTP_HOST="localhost")
    api.defaults["HTTP_AUTHORIZATION"] = "Bearer " + raw
    listed = api.get("/api/v1/docs", {"page_size": "100"})
    assert listed.status_code == 200
    items = {item["id"]: item for item in listed.json()["data"]["items"]}
    item = items[wechat_doc.id]
    assert "type" not in item
    assert item["platform"] == {
        "code": "wechat",
        "name": "微信",
        "doctype_label": "微信稿件",
    }
    filtered = api.get("/api/v1/docs", {"platform": "wechat"})
    assert [row["id"] for row in filtered.json()["data"]["items"]] == [wechat_doc.id]
    bad = api.get("/api/v1/docs", {"platform": "missing"})
    assert bad.status_code == 400
    detail = api.get("/api/v1/docs/%d" % wechat_doc.id)
    assert detail.json()["data"]["platform"]["code"] == "wechat"
    content = api.get("/api/v1/docs/%d/content" % wechat_doc.id)
    content_data = content.json()["data"]
    assert content_data["platform"]["code"] == "wechat"
    assert "type" not in content_data

    # 令牌签发页的平台范围选项随平台表动态生成
    token_page = editor_client.get(reverse("api_token_new"))
    assert token_page.status_code == 200
    token_html = token_page.content.decode("utf-8")
    assert 'name="types" value="wechat"' in token_html
    assert "微信" in token_html


def test_doc_list_platform_read_has_no_per_row_queries(editor_client):
    """稿件列表预取平台外键，平台查询次数不随稿件行数增长。"""
    def platform_query_count(params):
        with CaptureQueriesContext(connection) as ctx:
            response = editor_client.get(reverse("docs_list"), params)
        assert response.status_code == 200
        return sum(
            1 for item in ctx.captured_queries
            if 'FROM "platforms"' in item["sql"]
        )

    _make_doc("__平台_N+1_1__", doc_type="standard")
    baseline = platform_query_count({"platform": "standard"})
    for index in range(2, 6):
        _make_doc("__平台_N+1_%d__" % index, doc_type="standard")
    assert platform_query_count({"platform": "standard"}) == baseline


def test_archive_apply_forms_validate_and_log(editor_client):
    reporter = OAUser.objects.create(username="__archive_rep__")
    doc = Doc.objects.create(
        title="__归档表单稿__", content="", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 10),
        ver=1, row_ver=1,
    )
    no_reporter = editor_client.post(
        reverse("archive_apply"), {"mode": "reporter", "action": "archive"})
    assert no_reporter.status_code == 302
    assert "level=warn" in no_reporter["Location"]

    bad_date = editor_client.post(
        reverse("archive_apply"), {"mode": "date", "from": "bad", "action": "archive"})
    assert bad_date.status_code == 302
    assert "level=warn" in bad_date["Location"]

    archived = editor_client.post(
        reverse("archive_apply"),
        {"mode": "reporter", "reporters": str(reporter.id), "action": "archive"},
    )
    assert archived.status_code == 302 and "result=" in archived["Location"]
    doc.refresh_from_db()
    assert doc.pool == 1

    editor_client.post(reverse("archive_apply"), {"action": "set_include", "on": "on"})
    from core.models import SiteSetting

    setting = SiteSetting.objects.get(setting_key="archive_include")
    assert setting.setting_value == ""


def test_scoring_toggle_platform(editor_client):
    platform = _add_platform(editor_client, "tv", "电视", scorable="0")
    reporter = OAUser.objects.create(username="__plat_tv_rep")
    doc = _make_doc(
        "__平台_电视稿__", doc_type=platform.code,
        docdata=datetime(2026, 11, 11, 9, 0),
    )
    DocReporter.objects.create(doc_id=doc.id, user_id=reporter.id, score=None)
    page = editor_client.get(reverse("scores"), {"m": "2026-11"})
    assert "__平台_电视稿__" not in page.content.decode("utf-8")

    editor_client.post(
        reverse("tag_platform_save", args=["tv"]),
        {
            "name": "电视", "color": "#D4EFDF", "icon": "bi-tv",
            "sortno": "6", "enabled": "1", "scorable": "1",
            "doctype_label": "电视稿件",
        },
    )
    page = editor_client.get(reverse("scores"), {"m": "2026-11"})
    html = page.content.decode("utf-8")
    assert "__平台_电视稿__" in html
    assert "电视" in html
