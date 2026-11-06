"""API v1 端点集成用例（独立 PG 测试库；默认不跑）。

    pytest -m integration tests/test_api_integration.py
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.test import Client

from core.api.auth import create_token
from core.models import ApiToken, Doc, DocTag, OAUser, Rundown, RundownItem, Tag

pytestmark = pytest.mark.integration


def _client(token: str | None = None) -> Client:
    client = Client(HTTP_HOST="localhost")
    if token:
        client.defaults["HTTP_AUTHORIZATION"] = "Bearer " + token
    return client


def _body(response) -> dict:
    return json.loads(response.content.decode("utf-8"))


@pytest.fixture
def token(db):
    raw, _obj = create_token(
        "字幕组", ["docs.read", "docs.text", "rundowns.read", "docforms.read"]
    )
    return raw


@pytest.fixture
def sample(db):
    reporter = OAUser.objects.create(username="api记者")
    tag = Tag.objects.create(name="api专栏", kind=3)
    doc = Doc.objects.create(
        DocTitle="测试稿件",
        DocContent="<p>主持人：今天上午报道。</p><p>【同期声】施工现场。</p>",
        DocData=datetime(2026, 11, 5, 10, 0),
        gjdata=datetime(2026, 11, 6, 8, 0),
        modtime=datetime(2026, 11, 6, 9, 0),
        Reporter=reporter.id,
        status=1,
        type=0,
    )
    DocTag.objects.create(doc_id=doc.id, tag_id=tag.id)
    other = Doc.objects.create(
        DocTitle="昨日稿件",
        DocContent="<p>昨日正文</p>",
        DocData=datetime(2026, 11, 4, 10, 0),
        gjdata=datetime(2026, 11, 5, 8, 0),
        modtime=datetime(2026, 11, 5, 9, 0),
        Reporter=reporter.id,
        status=2,
        type=1,
    )
    return {"doc": doc, "other": other, "reporter": reporter, "tag": tag}


def test_requires_bearer_token(db):
    response = _client().get("/api/v1/docs")
    assert response.status_code == 401
    body = _body(response)
    assert body["ok"] is False and body["error"]["code"] == "unauthorized"
    assert response["WWW-Authenticate"].startswith("Bearer")


def test_wrong_scope_and_method(db, token):
    raw, _obj = create_token("只读元数据", ["docs.read"])
    response = _client(raw).get("/api/v1/docs/1/content")
    assert response.status_code == 403
    assert _body(response)["error"]["code"] == "forbidden"

    response = _client(token).post("/api/v1/docs")
    assert response.status_code == 405
    assert _body(response)["error"]["code"] == "method_not_allowed"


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
    assert item["deleted_at"] is None


def test_docs_list_invalid_page_size(db, token):
    response = _client(token).get("/api/v1/docs", {"page_size": "101"})
    assert response.status_code == 400
    assert _body(response)["error"]["code"] == "invalid_param"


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
        DocTitle="历史稿件",
        DocContent="<p>旧稿正文</p>",
        DocData=datetime(2026, 11, 6, 7, 0),
        gjdata=datetime(2026, 11, 4, 8, 0),
        Reporter=sample["reporter"].id,
        status=1,
        type=0,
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
    rows = paras["data"]["paragraphs"]
    assert [row["kind"] for row in rows] == ["normal", "sync"]
    assert rows[1]["text"] == "【同期声】施工现场。"

    paras = _body(_client(token).get(path, {"format": "paragraphs", "sync": "0"}))
    assert [row["kind"] for row in paras["data"]["paragraphs"]] == ["normal", "normal"]

    response = _client(token).get(path, {"format": "pdf"})
    assert response.status_code == 400


def test_content_html_is_sanitized(db, token, sample):
    Doc.objects.filter(pk=sample["doc"].id).update(
        DocContent='<p>正文</p><script>alert(1)</script><img src=x onerror="alert(2)">'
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


def test_docform_endpoint(db, token, sample):
    response = _client(token).get("/api/v1/docforms/%d" % sample["doc"].id)
    data = _body(response)["data"]
    assert data["doc_id"] == sample["doc"].id
    assert data["head"]
    assert data["rows"][0]["cells"][0]["label"] == "稿件标题"
    # 标题按模板前缀拼接（有专栏标签时会带【…】）
    assert "测试稿件" in data["rows"][0]["cells"][0]["value"]

    response = _client(token).get("/api/v1/docforms/999999")
    assert response.status_code == 404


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


@pytest.mark.parametrize("state", ["revoked", "expired"])
def test_inactive_token_rejected(db, token, state):
    if state == "revoked":
        ApiToken.objects.update(revoked=True)
    else:
        ApiToken.objects.update(expires_at=datetime.now() - timedelta(days=1))
    response = _client(token).get("/api/v1/docs")
    assert response.status_code == 401
