"""API v1 端点集成用例（独立 PG 测试库；默认不跑）。

    pytest -m integration tests/test_api_integration.py
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from io import StringIO

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.management import call_command
from django.test import Client, override_settings

from core import permissions as perms_cat
from core import rbac
from core.api.auth import create_token, hash_token
from core.auth import populate_session
from core.models import (
    ApiToken,
    ApiTokenAudit,
    Doc,
    DocTag,
    OAUser,
    Rundown,
    RundownCol,
    RundownItem,
    Tag,
    WeChatStyle,
)

pytestmark = pytest.mark.integration


def _client(token: str | None = None) -> Client:
    client = Client(HTTP_HOST="localhost")
    if token:
        client.defaults["HTTP_AUTHORIZATION"] = "Bearer " + token
    return client


def _body(response) -> dict:
    return json.loads(response.content.decode("utf-8"))


def _session_client(uid: int, group: str = "") -> Client:
    """按账号 ID 建会话；测试库会重复使用 id，先清掉 rbac 的进程内缓存。"""
    if group:
        rbac.set_user_group(uid, group)
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


@pytest.fixture
def token(db):
    raw, _obj = create_token(
        "字幕制作", ["docs.read", "docs.text", "docs.deleted.read", "rundowns.read"]
    )
    return raw


@pytest.fixture
def sample(db):
    reporter = OAUser.objects.create(username="api记者")
    tag = Tag.objects.create(name="api专栏", kind=3)
    doc = Doc.objects.create(
        title="测试稿件",
        content="<p>主持人：今天上午报道。</p><p>【同期声】施工现场。</p>",
        submitted_at=datetime(2026, 11, 5, 10, 0),
        play_at=datetime(2026, 11, 6, 8, 0),
        modtime=datetime(2026, 11, 6, 9, 0),
        reporter_id=reporter.id,
        status=1,
        platform_id="standard",
    )
    DocTag.objects.create(doc_id=doc.id, tag_id=tag.id)
    other = Doc.objects.create(
        title="昨日稿件",
        content="<p>昨日正文</p>",
        submitted_at=datetime(2026, 11, 4, 10, 0),
        play_at=datetime(2026, 11, 5, 8, 0),
        modtime=datetime(2026, 11, 5, 9, 0),
        reporter_id=reporter.id,
        status=2,
        platform_id="newmedia",
    )
    return {"doc": doc, "other": other, "reporter": reporter, "tag": tag}


def test_requires_bearer_token(db):
    response = _client().get("/api/v1/docs")
    assert response.status_code == 401
    body = _body(response)
    assert body["ok"] is False and body["error"]["code"] == "unauthorized"
    assert response["WWW-Authenticate"].startswith("Bearer")


def test_public_api_docs_page_and_openapi(db):
    response = _client().get("/api/")
    assert response.status_code == 200
    body = response.content.decode()
    assert "开放 API" in body
    assert "/api/v1/docs" in body
    assert "/api/openapi.json" in body

    response = _client().get("/api/openapi.json")
    assert response.status_code == 200
    spec = _body(response)
    assert spec["openapi"].startswith("3.")
    assert "/api/v1/docs/{doc_id}/content" in spec["paths"]
    assert "/api/v1/rundowns" in spec["paths"]
    assert "/api/v1/rundown-cols" in spec["paths"]
    assert "/api/v1/tags" in spec["paths"]
    assert "/api/v1/themes" in spec["paths"]
    assert "/api/v1/render" in spec["paths"]
    assert spec["paths"]["/api/v1/wechat/themes"]["get"]["deprecated"] is True
    assert spec["paths"]["/api/v1/wechat/render"]["post"]["deprecated"] is True
    tags = [item["name"] for item in spec["tags"]]
    assert "内容编发" in tags and "公众号排版" not in tags
    params = spec["paths"]["/api/v1/docs/{doc_id}/content"]["get"]["parameters"]
    assert any(item["name"] == "format" for item in params)


def test_wrong_scope_and_method(db, token):
    raw, _obj = create_token("只读元数据", ["docs.read"])
    response = _client(raw).get("/api/v1/docs/1/content")
    assert response.status_code == 403
    assert _body(response)["error"]["code"] == "forbidden"

    response = _client(token).post("/api/v1/docs")
    assert response.status_code == 405
    assert _body(response)["error"]["code"] == "method_not_allowed"


def test_corrupt_data_scope_returns_json_error(db):
    raw, obj = create_token("坏策略", ["docs.read"])
    ApiToken.objects.filter(pk=obj.pk).update(data_scope="{not-json")
    response = _client(raw).get("/api/v1/docs")
    assert response.status_code == 500
    assert response["Content-Type"].startswith("application/json")
    assert _body(response)["error"]["code"] == "internal_error"


def test_data_scope_filters_docs_by_reporter(db, sample):
    outsider_reporter = OAUser.objects.create(username="外部记者")
    outsider = Doc.objects.create(
        title="外部稿件", content="<p>外部正文</p>",
        submitted_at=datetime(2026, 11, 6, 10, 0),
        play_at=datetime(2026, 11, 6, 8, 0),
        reporter_id=outsider_reporter.id, status=1, platform_id="standard",
    )
    raw, _obj = create_token(
        "指定记者", ["docs.read", "docs.text"],
        data_scope={
            "docs": {"mode": "restricted", "reporter_ids": [sample["reporter"].id]},
            "rundowns": {"mode": "all"},
        },
    )
    client = _client(raw)
    body = _body(client.get("/api/v1/docs"))
    ids = [item["id"] for item in body["data"]["items"]]
    assert outsider.id not in ids
    assert sample["doc"].id in ids
    assert client.get("/api/v1/docs/%d" % outsider.id).status_code == 404
    assert client.get("/api/v1/docs/%d/content" % outsider.id).status_code == 404


def test_data_scope_filters_rundowns_by_column(db):
    from datetime import date

    allowed = Rundown.objects.create(
        rdate=date(2026, 11, 6), title="允许栏目", colname="时政",
        create_time=datetime(2026, 11, 6, 8, 0))
    denied = Rundown.objects.create(
        rdate=date(2026, 11, 6), title="禁止栏目", colname="专题",
        create_time=datetime(2026, 11, 6, 8, 0))
    raw, _obj = create_token(
        "指定栏目", ["rundowns.read"],
        data_scope={
            "docs": {"mode": "all"},
            "rundowns": {"mode": "restricted", "colnames": ["时政"]},
        },
    )
    client = _client(raw)
    assert client.get("/api/v1/rundowns/%d" % allowed.id).status_code == 200
    assert client.get("/api/v1/rundowns/%d" % denied.id).status_code == 404
    ids = [item["id"] for item in _body(client.get("/api/v1/rundowns"))["data"]["items"]]
    assert ids == [allowed.id]


def test_include_deleted_requires_scope(db, sample):
    raw, _obj = create_token("不能同步删除", ["docs.read"])
    response = _client(raw).get("/api/v1/docs", {"include_deleted": "1"})
    assert response.status_code == 403
    assert _body(response)["error"]["code"] == "forbidden"


def test_docs_list_fields_and_paging(db, token, sample):
    response = _client(token).get("/api/v1/docs", {"page_size": "1", "page": "1"})
    assert response.status_code == 200
    body = _body(response)
    assert body["meta"] == {"page": 1, "page_size": 1, "total": 2, "pages": 2}
    item = body["data"]["items"][0]
    assert item["id"] == sample["doc"].id
    assert item["title"] == "测试稿件"
    assert item["gjdata"] == "2026-11-06"
    assert item["reporter"] == {"id": sample["reporter"].id, "name": "api记者"}
    assert item["tags"] == [{"id": sample["tag"].id, "name": "api专栏", "kind": 3}]
    assert item["content_url"] == "/api/v1/docs/%d/content" % sample["doc"].id
    assert item["paragraphs_url"] == (
        "/api/v1/docs/%d/content?format=paragraphs" % sample["doc"].id
    )
    assert item["deleted_at"] is None


def test_docs_list_invalid_page_size(db, token):
    response = _client(token).get("/api/v1/docs", {"page_size": "101"})
    assert response.status_code == 400
    assert _body(response)["error"]["code"] == "invalid_param"


def test_docs_list_sort_descending(db, token, sample):
    body = _body(_client(token).get("/api/v1/docs", {"sort": "id", "dir": "desc"}))
    ids = [item["id"] for item in body["data"]["items"]]
    assert ids == sorted(ids, reverse=True)
    assert ids[0] == sample["other"].id
    assert ids[-1] == sample["doc"].id


def test_docs_list_invalid_sort_params(db, token):
    for params in ({"sort": "title"}, {"sort": "id", "dir": "sideways"}):
        response = _client(token).get("/api/v1/docs", params)
        assert response.status_code == 400
        assert _body(response)["error"]["code"] == "invalid_param"


def test_docs_list_keyword_search(db, token, sample):
    response = _client(token).get("/api/v1/docs", {"q": "测试"})
    assert response.status_code == 200
    ids = [item["id"] for item in _body(response)["data"]["items"]]
    assert ids == [sample["doc"].id]
    missing = _client(token).get("/api/v1/docs", {"q": "不存在的标题"})
    assert _body(missing)["data"]["items"] == []


def test_wechat_theme_list_and_render_endpoint(db, token, sample):
    theme = WeChatStyle.objects.create(
        name="扩展主题", base="standard", tokens={"text_color": "#13579b"},
        enabled=True, sortno=1, created_at=datetime.now(), updated_at=datetime.now(),
    )
    client = _client(token)
    themes = client.get("/api/v1/themes")
    assert themes.status_code == 200
    keys = [item["key"] for item in _body(themes)["data"]["items"]]
    assert "standard" in keys and ("custom:%d" % theme.id) in keys
    assert all("tokens" not in item for item in _body(themes)["data"]["items"])
    for item in _body(themes)["data"]["items"]:
        assert "description" in item and "summary" in item and "accent" in item

    response = client.post("/api/v1/render", {
        "doc_id": str(sample["doc"].id),
        "theme": "custom:%d" % theme.id,
        "strip": "1",
        "exclude_roles": ["sync"],
    })
    assert response.status_code == 200
    data = _body(response)["data"]
    assert data["title"] == "测试稿件"
    assert "color:#13579b;" in data["body_html"]
    assert "施工现场" not in data["body_html"]
    assert "主持人：今天上午报道" in data["body_html"]
    assert data["body_html"].count("主持人：今天上午报道") == 1
    assert data["theme"]["key"] == "custom:%d" % theme.id
    assert data["source"]["id"] == sample["doc"].id

    stripped = client.post("/api/v1/render", {
        "doc_id": str(sample["doc"].id), "strip": "1",
    })
    assert stripped.status_code == 200
    plain = _body(stripped)["data"]
    assert "【同期声】" not in plain["body_html"]
    assert "施工现场" in plain["body_html"]
    assert plain["stats"]["marker_stripped"] == 1

    bad = client.post("/api/v1/render", {
        "doc_id": str(sample["doc"].id), "exclude_roles": ["unknown"],
    })
    assert bad.status_code == 400

    # 信息保留度：默认保留同期声完整括号标记中的职务/姓名；content 仅保留正文。
    Doc.objects.filter(pk=sample["doc"].id).update(
        content="<p>【同期声 职务 姓名：现场内容】</p><p>正文。</p>"
    )
    speaker = client.post("/api/v1/render", {
        "doc_id": str(sample["doc"].id), "strip": "1",
    })
    assert speaker.status_code == 200
    speaker_html = _body(speaker)["data"]["body_html"]
    assert "职务 姓名：现场内容" in speaker_html
    assert "【" not in speaker_html and "】" not in speaker_html
    plain = client.post("/api/v1/render", {
        "doc_id": str(sample["doc"].id), "strip": "1", "info_mode": "content",
    })
    assert plain.status_code == 200
    plain_html = _body(plain)["data"]["body_html"]
    assert "现场内容" in plain_html
    assert "职务" not in plain_html and "姓名" not in plain_html
    assert "【" not in plain_html and "】" not in plain_html
    kept = client.post("/api/v1/render", {
        "doc_id": str(sample["doc"].id), "strip": "0",
    })
    assert kept.status_code == 200
    assert "【同期声 职务 姓名：现场内容】" in _body(kept)["data"]["body_html"]
    assert client.post("/api/v1/render", {
        "doc_id": str(sample["doc"].id), "info_mode": "unknown",
    }).status_code == 400

    raw, _obj = create_token("只读扩展主题", ["docs.read"])
    read_only = _client(raw)
    assert read_only.get("/api/v1/themes").status_code == 200
    assert read_only.post("/api/v1/render", {
        "doc_id": str(sample["doc"].id),
    }).status_code == 403

    # 旧 /api/v1/wechat/* 路径保留兼容并返回 Deprecation 头
    legacy = client.get("/api/v1/wechat/themes")
    assert legacy.status_code == 200 and legacy["Deprecation"] == "true"
    legacy_render = client.post("/api/v1/wechat/render", {
        "doc_id": str(sample["doc"].id),
    })
    assert legacy_render.status_code == 200 and legacy_render["Deprecation"] == "true"


def test_wechat_render_block_styles_overrides_and_validation(db, token, sample):
    doc = sample["doc"]
    Doc.objects.filter(pk=doc.id).update(
        content="<p>没有标记的段落。</p><p>第二段。</p><h2>小标题</h2>"
    )
    client = _client(token)
    base = client.post("/api/v1/render", {"doc_id": str(doc.id)})
    assert base.status_code == 200
    data = _body(base)["data"]
    assert [block["id"] for block in data["blocks"]] == ["b1", "b2"]
    assert data["blocks"][0]["auto_style"] == "body"
    catalog = {item["key"]: item for item in data["style_catalog"]}
    assert {"body", "lead", "sync", "scene", "signature"} <= set(catalog)
    catalog_keys = [item["key"] for item in data["style_catalog"]]
    assert catalog_keys[-1] == "body"
    assert all(
        item["customized"] for item in data["style_catalog"] if item["key"] != "body"
    )
    assert data["style_catalog"][-1]["customized"] is False
    assert data["stats"]["block_count"] == 2
    assert data["stats"]["manual_style_count"] == 0

    overridden = client.post("/api/v1/render", {
        "doc_id": str(doc.id),
        "block_styles": json.dumps({"b1": "sync"}),
    })
    assert overridden.status_code == 200
    themed = _body(overridden)["data"]
    assert themed["body_html"] != data["body_html"]
    assert "background-color:#f4f6f9;" in themed["body_html"]
    assert themed["blocks"][0]["style_key"] == "sync"
    assert themed["blocks"][0]["manual"] is True
    assert themed["blocks"][1]["style_key"] == "body"
    assert themed["stats"]["manual_style_count"] == 1

    now = datetime.now()
    theme = WeChatStyle.objects.create(
        name="API手动样式主题", base="standard", tokens={}, elements={},
        markers={"关注": {
            "variant": "soft", "background": "#eef4fb", "accent": "", "bold": True,
        }},
        created_at=now, updated_at=now, enabled=True,
    )
    custom = client.post("/api/v1/render", {
        "doc_id": str(doc.id),
        "theme": "custom:%d" % theme.id,
        "block_styles": json.dumps({"b2": "marker:关注"}),
    })
    assert custom.status_code == 200
    custom_data = _body(custom)["data"]
    assert "background-color:#eef4fb;" in custom_data["body_html"]
    assert "font-weight:700;" in custom_data["body_html"]
    assert custom_data["blocks"][1]["style_key"] == "marker:关注"
    assert custom_data["blocks"][1]["style_label"] == "关注（浅底色块）"
    assert {item["key"] for item in custom_data["style_catalog"]} >= {
        "body", "lead", "sync", "scene", "signature", "marker:关注",
    }
    custom_keys = [item["key"] for item in custom_data["style_catalog"]]
    assert custom_keys[0] == "marker:关注" and custom_keys[-1] == "body"
    assert custom_data["style_catalog"][0]["customized"] is True

    for bad in (
        "{bad",
        "[]",
        json.dumps({"b1": "unknown-style"}),
        json.dumps({"b99": "sync"}),
        json.dumps({"x1": "sync"}),
    ):
        response = client.post("/api/v1/render", {
            "doc_id": str(doc.id), "block_styles": bad,
        })
        assert response.status_code == 400, bad
        assert _body(response)["error"]["code"] == "invalid_param"

    hidden = client.post("/api/v1/render", {
        "doc_id": str(doc.id),
        "exclude_blocks": json.dumps(["b1"]),
    })
    assert hidden.status_code == 200
    hidden_data = _body(hidden)["data"]
    assert "没有标记的段落" not in hidden_data["body_html"]
    assert "第二段" in hidden_data["body_html"]
    assert [block["id"] for block in hidden_data["blocks"]] == ["b1", "b2"]
    assert hidden_data["blocks"][0]["included"] is False
    assert hidden_data["blocks"][1]["included"] is True
    assert hidden_data["stats"]["hidden_block_count"] == 1

    for bad_exclude in (
        "{bad",
        json.dumps({"b1": True}),
        json.dumps(["b99"]),
        json.dumps(["x1"]),
        json.dumps(["b1", 2]),
    ):
        response = client.post("/api/v1/render", {
            "doc_id": str(doc.id), "exclude_blocks": bad_exclude,
        })
        assert response.status_code == 400, bad_exclude
        assert _body(response)["error"]["code"] == "invalid_param"


def test_wechat_render_ignores_extension_origin_csrf(db, token, sample):
    """Bearer API 由扩展 POST 调用；moz-extension/chrome-extension origin 不应触发 CSRF 403。"""
    client = Client(HTTP_HOST="localhost", enforce_csrf_checks=True)
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer " + token
    for origin in ("moz-extension://4e4364e1-cd9a-48e1-b8f8-8def7df9605b",
                   "chrome-extension://abcdefghijklmnopabcdefghijklmnop"):
        response = client.post(
            "/api/v1/render",
            {"doc_id": str(sample["doc"].id), "strip": "1"},
            HTTP_ORIGIN=origin,
        )
        assert response.status_code == 200
        assert _body(response)["ok"] is True
        assert response["Access-Control-Allow-Origin"] == origin
        assert response["Vary"] == "Origin"


def test_extension_origin_preflight_allows_bearer_api(db):
    """扩展主机权限不可用时走 CORS 预检；只放行扩展 origin，普通网页仍不开放。"""
    client = Client(HTTP_HOST="localhost")
    for origin in ("moz-extension://4e4364e1-cd9a-48e1-b8f8-8def7df9605b",
                   "chrome-extension://abcdefghijklmnopabcdefghijklmnop"):
        response = client.options(
            "/api/v1/themes",
            HTTP_ORIGIN=origin,
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization",
        )
        assert response.status_code == 204
        assert response["Access-Control-Allow-Origin"] == origin
        assert "Authorization" in response["Access-Control-Allow-Headers"]
        assert response["Access-Control-Allow-Methods"] == "GET, OPTIONS"
        assert response["Vary"] == "Origin"

    web = client.options(
        "/api/v1/themes",
        HTTP_ORIGIN="https://example.com",
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
    )
    assert web.status_code == 405
    assert "Access-Control-Allow-Origin" not in web

    private = client.options(
        "/api/v1/themes",
        HTTP_ORIGIN="chrome-extension://abcdefghijklmnopabcdefghijklmnop",
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
        HTTP_ACCESS_CONTROL_REQUEST_PRIVATE_NETWORK="true",
    )
    assert "Access-Control-Allow-Private-Network" not in private
    with override_settings(API_ALLOW_PRIVATE_NETWORK=True):
        private = client.options(
            "/api/v1/themes",
            HTTP_ORIGIN="chrome-extension://abcdefghijklmnopabcdefghijklmnop",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
            HTTP_ACCESS_CONTROL_REQUEST_PRIVATE_NETWORK="true",
        )
        assert private["Access-Control-Allow-Private-Network"] == "true"


def test_extension_cors_origin_whitelist(db):
    client = Client(HTTP_HOST="localhost")
    origin = "moz-extension://4e4364e1-cd9a-48e1-b8f8-8def7df9605b"
    with override_settings(EXTENSION_CORS_ORIGINS=["chrome-extension://allowed"]):
        blocked = client.options(
            "/api/v1/themes", HTTP_ORIGIN=origin,
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
        )
        assert blocked.status_code == 405
        assert "Access-Control-Allow-Origin" not in blocked
        allowed = client.options(
            "/api/v1/themes", HTTP_ORIGIN="chrome-extension://allowed",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
        )
        assert allowed.status_code == 204
        assert allowed["Access-Control-Allow-Origin"] == "chrome-extension://allowed"


def test_api_token_rate_limit(db, token):
    with override_settings(API_RATE_LIMIT_PER_MINUTE=2, API_IP_RATE_LIMIT_PER_MINUTE=1000):
        client = _client(token)
        for _ in range(2):
            assert client.get("/api/v1/themes").status_code == 200
        limited = client.get("/api/v1/themes")
        assert limited.status_code == 429
        assert _body(limited)["error"]["code"] == "rate_limited"
        assert int(limited["Retry-After"]) >= 1


def test_api_ip_rate_limit(db):
    with override_settings(API_IP_RATE_LIMIT_PER_MINUTE=1):
        client = _client()
        assert client.get("/api/v1/themes").status_code == 401
        limited = client.get("/api/v1/themes")
        assert limited.status_code == 429
        assert _body(limited)["error"]["code"] == "rate_limited"


def test_docs_list_filters(db, token, sample):
    response = _client(token).get("/api/v1/docs", {"status": "2"})
    assert [item["id"] for item in _body(response)["data"]["items"]] == [sample["other"].id]

    response = _client(token).get("/api/v1/docs", {"tag": str(sample["tag"].id)})
    assert [item["id"] for item in _body(response)["data"]["items"]] == [sample["doc"].id]

    response = _client(token).get("/api/v1/docs", {"gjdata_from": "2026-11-06"})
    assert [item["id"] for item in _body(response)["data"]["items"]] == [sample["doc"].id]

    response = _client(token).get("/api/v1/docs", {"reporter": str(sample["reporter"].id)})
    assert len(_body(response)["data"]["items"]) == 2

    response = _client(token).get("/api/v1/docs", {"status": "9"})
    assert response.status_code == 400


def test_docs_include_deleted(db, token, sample):
    Doc.objects.filter(pk=sample["other"].id).update(deleted_at=datetime.now())
    response = _client(token).get("/api/v1/docs")
    ids = [item["id"] for item in _body(response)["data"]["items"]]
    assert sample["other"].id not in ids

    response = _client(token).get("/api/v1/docs", {"include_deleted": "1"})
    items = _body(response)["data"]["items"]
    deleted = [item for item in items if item["id"] == sample["other"].id][0]
    assert deleted["deleted_at"]


def test_docs_updated_since(db, token, sample):
    since = "2026-11-06 00:00:00"
    response = _client(token).get("/api/v1/docs", {"updated_since": since})
    ids = [item["id"] for item in _body(response)["data"]["items"]]
    assert ids == [sample["doc"].id]


def test_docs_updated_since_falls_back_to_docdata(db, token, sample):
    legacy = Doc.objects.create(
        title="历史稿件",
        content="<p>旧稿正文</p>",
        submitted_at=datetime(2026, 11, 6, 7, 0),
        play_at=datetime(2026, 11, 4, 8, 0),
        reporter_id=sample["reporter"].id,
        status=1,
        platform_id="standard",
    )
    assert legacy.modtime is None
    response = _client(token).get(
        "/api/v1/docs", {"updated_since": "2026-11-06 00:00:00"}
    )
    items = _body(response)["data"]["items"]
    assert {item["id"] for item in items} == {sample["doc"].id, legacy.id}
    legacy_item = [item for item in items if item["id"] == legacy.id][0]
    assert legacy_item["updated_at"] == "2026-11-06 07:00:00"


def test_doc_detail_and_404(db, token, sample):
    response = _client(token).get("/api/v1/docs/%d" % sample["doc"].id)
    body = _body(response)
    assert response.status_code == 200
    assert body["data"]["etag"]
    assert body["data"]["ver"] == 1

    response = _client(token).get("/api/v1/docs/999999")
    assert response.status_code == 404
    assert _body(response)["error"]["code"] == "not_found"


def test_content_formats_and_sync(db, token, sample):
    path = "/api/v1/docs/%d/content" % sample["doc"].id

    html = _body(_client(token).get(path, {"format": "html"}))
    assert html["data"]["format"] == "html"
    assert "<p>" in html["data"]["content"]

    plain = _body(_client(token).get(path, {"format": "plain"}))
    assert plain["data"]["content"].split("\n")[0] == "主持人：今天上午报道。"

    paras = _body(_client(token).get(path, {"format": "paragraphs"}))
    data = paras["data"]
    assert data["title"] == "测试稿件"
    assert data["gjdata"] == "2026-11-06"
    assert data["etag"]
    rows = data["paragraphs"]
    assert [row["kind"] for row in rows] == ["normal", "sync"]
    assert [row["role"] for row in rows] == ["body", "sync"]
    assert rows[1]["text"] == "【同期声】施工现场。"
    assert rows[1]["marker"] == "【同期声】"

    paras = _body(_client(token).get(path, {"format": "paragraphs", "sync": "0"}))
    assert [row["kind"] for row in paras["data"]["paragraphs"]] == ["normal", "normal"]
    assert [row["role"] for row in paras["data"]["paragraphs"]] == ["body", "sync"]

    response = _client(token).get(path, {"format": "pdf"})
    assert response.status_code == 400


def test_content_paragraph_roles_scene_and_signature(db, token, sample):
    Doc.objects.filter(pk=sample["doc"].id).update(
        content=(
            "<p>【导语】今天上午报道。</p>"
            "<p>【现场声】机器轰鸣。</p>"
            "<p>【正文】现场施工继续。</p>"
            "<p>记者/张三</p>"
        )
    )
    response = _client(token).get(
        "/api/v1/docs/%d/content" % sample["doc"].id, {"format": "paragraphs"}
    )
    rows = _body(response)["data"]["paragraphs"]
    assert [row["role"] for row in rows] == ["lead", "scene", "body", "signature"]
    assert [row["kind"] for row in rows] == ["normal", "scene", "normal", "normal"]
    assert rows[0]["marker"] == "【导语】"
    assert rows[1]["marker"] == "【现场声】"
    assert rows[2]["marker"] == "【正文】"
    assert rows[3]["marker"] == ""


def test_content_excludes_repeated_title_from_body(db, token, sample):
    Doc.objects.filter(pk=sample["doc"].id).update(
        content="<p>【标题】测试稿件</p><p>正文第一段。</p>"
    )
    path = "/api/v1/docs/%d/content" % sample["doc"].id

    html = _body(_client(token).get(path, {"format": "html"}))["data"]["content"]
    assert "测试稿件" not in html
    assert "正文第一段" in html

    plain = _body(_client(token).get(path, {"format": "plain"}))["data"]["content"]
    assert "测试稿件" not in plain
    assert plain.startswith("正文第一段")

    rows = _body(_client(token).get(path, {"format": "paragraphs"}))["data"]["paragraphs"]
    assert [row["text"] for row in rows] == ["正文第一段。"]


def test_content_html_is_sanitized(db, token, sample):
    Doc.objects.filter(pk=sample["doc"].id).update(
        content='<p>正文</p><script>alert(1)</script><img src=x onerror="alert(2)">'
    )
    response = _client(token).get(
        "/api/v1/docs/%d/content" % sample["doc"].id, {"format": "html"}
    )
    content = _body(response)["data"]["content"]
    assert "script" not in content and "onerror" not in content
    assert "正文" in content


def test_rundown_endpoint(db, token, sample):
    rundown = Rundown.objects.create(
        rdate=datetime(2026, 11, 6).date(), title="晚间新闻", status=1,
        create_time=datetime(2026, 11, 6, 10, 0),
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, item_type=0, doc_id=sample["doc"].id,
        colname="本台消息", title="测试条目", reporter="张三",
        duration="02:30", source="",
    )
    response = _client(token).get("/api/v1/rundowns/%d" % rundown.id)
    data = _body(response)["data"]
    assert data["rdate"] == "2026-11-06"
    assert data["items"][0]["doc_id"] == sample["doc"].id
    assert data["items"][0]["duration"] == "02:30"

    response = _client(token).get("/api/v1/rundowns/999999")
    assert response.status_code == 404


def test_rundowns_list_fields_filters_and_paging(db, token):
    from datetime import date

    first = Rundown.objects.create(
        rdate=date(2026, 12, 6), title="晚间新闻", colname="时政", status=1,
        create_time=datetime(2026, 12, 6, 10, 0),
    )
    second = Rundown.objects.create(
        rdate=date(2026, 12, 5), title="午间新闻", colname="专题", status=0,
        create_time=datetime(2026, 12, 5, 10, 0),
        mod_time=datetime(2026, 12, 5, 11, 0),
    )
    RundownItem.objects.create(rundown_id=first.id, sortno=1, title="条目一")
    RundownItem.objects.create(rundown_id=first.id, sortno=2, title="条目二")

    response = _client(token).get("/api/v1/rundowns")
    body = _body(response)
    assert response.status_code == 200
    assert [item["id"] for item in body["data"]["items"]] == [first.id, second.id]
    assert body["meta"] == {"page": 1, "page_size": 20, "total": 2, "pages": 1}
    item = body["data"]["items"][0]
    assert item["rdate"] == "2026-12-06"
    assert item["title"] == "晚间新闻"
    assert item["colname"] == "时政"
    assert item["item_count"] == 2
    assert item["updated_at"] == "2026-12-06 10:00:00"
    assert item["detail_url"] == "/api/v1/rundowns/%d" % first.id
    assert "creator_name" not in item
    assert body["data"]["items"][1]["updated_at"] == "2026-12-05 11:00:00"

    body = _body(_client(token).get("/api/v1/rundowns", {"rdate_from": "2026-12-06"}))
    assert [item["id"] for item in body["data"]["items"]] == [first.id]
    body = _body(_client(token).get("/api/v1/rundowns", {"col": "专题"}))
    assert [item["id"] for item in body["data"]["items"]] == [second.id]
    body = _body(_client(token).get("/api/v1/rundowns", {"status": "0"}))
    assert [item["id"] for item in body["data"]["items"]] == [second.id]
    body = _body(_client(token).get("/api/v1/rundowns", {"kw": "晚间"}))
    assert [item["id"] for item in body["data"]["items"]] == [first.id]

    body = _body(_client(token).get("/api/v1/rundowns", {"page_size": "1", "page": "2"}))
    assert [item["id"] for item in body["data"]["items"]] == [second.id]
    assert body["meta"]["pages"] == 2
    assert _client(token).get("/api/v1/rundowns", {"page_size": "101"}).status_code == 400


def test_rundown_api_p2_fields_and_owner_filter(db, token, sample):
    """P2：串联单接口增加状态键、负责人、展示标题/计划时长与稿件摘要，并支持负责人过滤。"""
    from datetime import date

    rundown = Rundown.objects.create(
        rdate=date(2026, 12, 7), title="接口联动", status=2,
        owner_name="张三", create_time=datetime(2026, 12, 7, 10, 0),
        mod_time=datetime(2026, 12, 7, 11, 0),
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, item_type=0, doc_id=sample["doc"].id,
        colname="时政", title="展示标题", reporter="李四", duration="2:30",
        planned_duration_seconds=150, source="标准",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=2, item_type=1, title="自拟条目",
        duration="0:30", planned_duration_seconds=30,
    )
    data = _body(_client(token).get("/api/v1/rundowns/%d" % rundown.id))["data"]
    assert data["status_key"] == "finalized"
    assert data["owner"] == "张三"
    assert data["updated_at"] == "2026-12-07 11:00:00"
    first = data["items"][0]
    assert first["display_title"] == "展示标题"
    assert first["planned_duration_seconds"] == 150
    assert first["doc"]["id"] == sample["doc"].id
    assert first["doc"]["status"] == 1 and first["doc"]["deleted"] is False
    assert data["items"][1]["doc"] is None

    listing = _body(_client(token).get("/api/v1/rundowns", {"owner": "张"}))["data"]["items"]
    assert [row["id"] for row in listing] == [rundown.id]
    assert listing[0]["status_key"] == "finalized"
    assert listing[0]["owner"] == "张三"


def test_rundown_cols_respects_data_scope(db):
    from datetime import date

    RundownCol.objects.create(name="时政", sortno=10)
    RundownCol.objects.create(name="专题", sortno=20)
    Rundown.objects.create(
        rdate=date(2026, 12, 6), title="时政串联单", colname="时政",
        create_time=datetime(2026, 12, 6, 8, 0),
    )
    Rundown.objects.create(
        rdate=date(2026, 12, 6), title="专题串联单", colname="专题",
        create_time=datetime(2026, 12, 6, 8, 0),
    )
    raw, _obj = create_token(
        "指定栏目字典", ["rundowns.read"],
        data_scope={
            "docs": {"mode": "all"},
            "rundowns": {"mode": "restricted", "colnames": ["时政"]},
        },
    )
    names = [
        item["name"]
        for item in _body(_client(raw).get("/api/v1/rundown-cols"))["data"]["items"]
    ]
    assert names == ["时政"]

    full_raw, _obj = create_token(
        "全量字典", ["rundowns.read"],
        data_scope={"docs": {"mode": "all"}, "rundowns": {"mode": "all"}},
    )
    names = [
        item["name"]
        for item in _body(_client(full_raw).get("/api/v1/rundown-cols"))["data"]["items"]
    ]
    assert names == ["时政", "专题"]


def test_tags_endpoint_and_scope(db, token, sample):
    other_tag = Tag.objects.create(name="api类型", kind=2)
    response = _client(token).get("/api/v1/tags")
    assert response.status_code == 200
    items = _body(response)["data"]["items"]
    assert {item["name"] for item in items} == {"api专栏", "api类型"}
    assert all("color" not in item for item in items)

    items = _body(_client(token).get("/api/v1/tags", {"kind": "2"}))["data"]["items"]
    assert [item["id"] for item in items] == [other_tag.id]
    assert _client(token).get("/api/v1/tags", {"kind": "9"}).status_code == 400

    raw, _obj = create_token(
        "指定标签字典", ["docs.read"],
        data_scope={
            "docs": {"mode": "restricted", "tag_ids": [sample["tag"].id]},
            "rundowns": {"mode": "all"},
        },
    )
    items = _body(_client(raw).get("/api/v1/tags"))["data"]["items"]
    assert [item["id"] for item in items] == [sample["tag"].id]


def test_rundown_endpoints_require_scope(db):
    raw, _obj = create_token("只读稿件", ["docs.read"])
    assert _client(raw).get("/api/v1/rundowns").status_code == 403
    assert _client(raw).get("/api/v1/rundown-cols").status_code == 403


def test_docform_endpoint_is_retired(db, token, sample):
    """旧网页版式拆除后，docforms 端点不再提供。"""
    assert _client(token).get("/api/v1/docforms/%d" % sample["doc"].id).status_code == 404


def test_apitoken_command_create_list_revoke(db):
    out = StringIO()
    call_command(
        "apitoken", "create", "--name", "命令行签发",
        "--scopes", "docs.read", "--json", stdout=out,
    )
    payload = json.loads(out.getvalue())
    raw = payload["token"]
    assert isinstance(payload["id"], int) and raw.startswith("oa_")

    response = _client(raw).get("/api/v1/docs")
    assert response.status_code == 200

    out = StringIO()
    call_command("apitoken", "list", "--json", stdout=out)
    listing = json.loads(out.getvalue())
    assert listing["items"][0]["scopes"] == ["docs.read"]

    call_command("apitoken", "revoke", str(payload["id"]))
    response = _client(raw).get("/api/v1/docs")
    assert response.status_code == 401


def test_apitoken_cli_update_and_rotate(db):
    out = StringIO()
    call_command("apitoken", "create", "--name", "CLI编辑", "--scopes", "docs.read",
                 "--json", stdout=out)
    created = json.loads(out.getvalue())
    old_raw, token_id = created["token"], created["id"]

    out = StringIO()
    call_command(
        "apitoken", "update", str(token_id), "--name", "CLI编辑后",
        "--scopes", "docs.read,docs.text",
        "--data-scope",
        '{"docs":{"mode":"restricted","reporter_ids":[1]},"rundowns":{"mode":"all"}}',
        "--json", stdout=out,
    )
    updated = json.loads(out.getvalue())
    assert updated["name"] == "CLI编辑后"
    assert updated["scopes"] == ["docs.read", "docs.text"]
    assert updated["data_scope"]["docs"]["reporter_ids"] == [1]

    out = StringIO()
    call_command("apitoken", "rotate", str(token_id), "--json", stdout=out)
    rotated = json.loads(out.getvalue())
    assert rotated["token"] != old_raw
    assert _client(old_raw).get("/api/v1/docs").status_code == 401
    assert _client(rotated["token"]).get("/api/v1/docs").status_code == 200


@pytest.mark.parametrize("state", ["revoked", "expired"])
def test_inactive_token_rejected(db, token, state):
    if state == "revoked":
        ApiToken.objects.update(revoked=True)
    else:
        ApiToken.objects.update(expires_at=datetime.now() - timedelta(days=1))
    response = _client(token).get("/api/v1/docs")
    assert response.status_code == 401


# ---------------------------------------------------------------- 管理页（CLI 的 GUI 薄包装）
def test_api_gui_requires_permission(db):
    user = OAUser.objects.create(username="__gui_reporter__")
    response = _session_client(user.id).get("/api-tokens/")
    assert response.status_code == 403


def test_api_gui_create_list_revoke(db):
    admin = OAUser.objects.create(username="__gui_admin__")
    client = _session_client(admin.id, "admin")

    response = client.get("/api-tokens/")
    assert response.status_code == 200
    page = response.content.decode()
    assert "API 管理" in page
    # 列表页只浏览/吊销；签发表单在独立页面，避免一屏多个表单。
    assert 'name="action" value="create"' not in page
    assert "/api-tokens/new/" in page

    response = client.post(
        "/api-tokens/new/",
        {
            "action": "create",
            "name": "页面签发",
            "scopes": ["docs.read", "docs.text"],
            "expires": "2026-12-31",
            "docs_mode": "all",
            "rundown_mode": "all",
        },
    )
    assert response.status_code == 200
    body = response.content.decode()
    raw = re.search(r"oa_[A-Za-z0-9_-]+", body)
    assert raw, "页面上必须一次性显示令牌明文"
    assert "明文仅显示一次" in body

    saved = ApiToken.objects.get(name="页面签发")
    assert saved.scopes == "docs.read,docs.text"
    assert saved.expires_at == datetime(2026, 12, 31, 23, 59, 59)
    assert saved.token_hash == hash_token(raw.group(0))

    # 页面签发出来的明文必须能直接通过 API；否则需要区分是 token 本身、
    # 数据库来源还是 Apache 未透传 Authorization。
    api_response = _client(raw.group(0)).get("/api/v1/docs")
    assert api_response.status_code == 200

    response = client.get("/api-tokens/")
    assert "页面签发" in response.content.decode()

    response = client.post(
        "/api-tokens/", {"action": "revoke", "target": str(saved.id)}
    )
    assert response.status_code == 302
    assert response["Location"] == "/api-tokens/?show=revoked&msg=revoked"
    saved.refresh_from_db()
    assert saved.revoked is True

    # 吊销后默认列表不再展示该令牌，切到“已吊销”才可见。
    active_page = client.get("/api-tokens/")
    assert active_page.status_code == 200
    assert "页面签发" not in active_page.content.decode()
    revoked_page = client.get("/api-tokens/?show=revoked")
    assert revoked_page.status_code == 200
    assert "页面签发" in revoked_page.content.decode()


def test_api_gui_edit_scope_and_rotate(db):
    admin = OAUser.objects.create(username="__gui_edit_admin__")
    reporter = OAUser.objects.create(username="__gui_edit_rep__")
    client = _session_client(admin.id, "admin")
    raw, token = create_token("待编辑令牌", ["docs.read"])

    page = client.get("/api-tokens/%d/edit/" % token.id)
    assert page.status_code == 200
    html = page.content.decode()
    assert "编辑令牌" in html
    assert "权限与可见范围" in html
    assert 'name="action" value="create"' not in html

    response = client.post("/api-tokens/%d/edit/" % token.id, {
        "action": "update",
        "id": str(token.id),
        "name": "编辑后令牌",
        "scopes": ["docs.read", "docs.text"],
        "expires": "2026-12-31",
        "docs_mode": "restricted",
        "reporter_ids": [str(reporter.id)],
        "rundown_mode": "all",
    })
    assert response.status_code == 302
    token.refresh_from_db()
    assert token.name == "编辑后令牌"
    assert set(token.scopes.split(",")) == {"docs.read", "docs.text"}
    assert token.data_scope["docs"]["mode"] == "restricted"
    assert token.data_scope["docs"]["reporter_ids"] == [reporter.id]

    response = client.post("/api-tokens/%d/edit/" % token.id, {
        "action": "rotate", "id": str(token.id),
    })
    assert response.status_code == 200
    body = response.content.decode()
    new_raw = re.search(r"oa_[A-Za-z0-9_-]+", body)
    assert new_raw and new_raw.group(0) != raw
    assert _client(raw).get("/api/v1/docs").status_code == 401
    assert _client(new_raw.group(0)).get("/api/v1/docs").status_code == 200
    assert ApiTokenAudit.objects.filter(
        token_id=token.id, action__in=["update", "rotate"]).count() == 2


def test_api_gui_rejects_bad_scope(db):
    admin = OAUser.objects.create(username="__gui_admin__")
    client = _session_client(admin.id, "admin")
    response = client.post(
        "/api-tokens/new/",
        {"action": "create", "name": "错误范围", "scopes": ["docs.write"]},
    )
    assert response.status_code == 200
    assert "未知 scope" in response.content.decode()
    assert ApiToken.objects.count() == 0


def test_rbac_uses_django_auth_tables(db):
    """RBAC 存储已迁入 Django auth_group / auth_permission。"""
    from django.contrib.auth.models import Group

    group = Group.objects.get(name="admin")
    assert "api.manage" in set(
        group.permissions.values_list("codename", flat=True)
    )

    rbac.save_group("custom_test", "测试组", {"docs.view"})
    rbac.bust_cache()
    spec = rbac.group_spec("custom_test", force=True)
    assert spec["label"] == "测试组"
    assert spec["perms"] == {"docs.view"}
    rbac.delete_group("custom_test")
    rbac.bust_cache()
    assert rbac.group_spec("custom_test", force=True) is None
