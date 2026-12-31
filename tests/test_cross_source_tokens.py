"""跨数据源令牌装配与全局静态令牌。"""

from __future__ import annotations

import zipfile
from datetime import date, datetime
from io import BytesIO

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from docx import Document

from core import rbac
from core.auth import populate_session
from core.models import Doc, OAUser, Rundown, RundownItem, StaticToken
from core.output import assemble
from core.output.contracts import known_tokens, merged_header, scan_tokens
from core.output.templates import save_output_template
from core.rd_output import rundown_docx_bytes

pytestmark = pytest.mark.integration


def _session_client(uid: int) -> Client:
    rbac.set_user_group(uid, "admin")
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


@pytest.fixture
def editor_client(db):
    user = OAUser.objects.create(username="__cross_editor__")
    return _session_client(user.id)


@pytest.fixture
def media_root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
    return tmp_path


def _docx_text(data: bytes) -> str:
    document = Document(BytesIO(data))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)


@pytest.mark.unit
def test_contract_lists_cross_source_tokens():
    tokens = known_tokens("rundown")
    assert "{i_doc_title}" in tokens
    assert "{doc_count}" in tokens
    assert "{rd_title}" in tokens
    assert scan_tokens("正文 {i_rd_title} 与 {temp_name}") == {"{i_rd_title}", "{temp_name}"}


def test_static_token_page_crud_and_merge(editor_client, db):
    response = editor_client.post("/templates/tokens/", {
        "action": "static_token_save", "key": "temp_name", "label": "临时人名",
        "value": "张三", "enabled": "1", "sortno": "0",
    })
    assert response.status_code == 302
    assert "msg=tokenok" in response["Location"]
    row = StaticToken.objects.get(key="temp_name")
    assert row.value == "张三"

    html = editor_client.get("/templates/tokens/").content.decode("utf-8")
    assert "temp_name" in html and "张三" in html

    merged = merged_header({"{temp_name}": "真实数据", "{i_title}": "真实标题"})
    assert merged["{temp_name}"] == "真实数据", "真实数据应优先于静态令牌"
    assert merged["{i_title}"] == "真实标题"

    updated = editor_client.post("/templates/tokens/", {
        "action": "static_token_save", "id": str(row.id), "key": "temp_name",
        "label": "临时人名改", "value": "李四", "enabled": "1", "sortno": "1",
    })
    assert updated.status_code == 302 and "msg=tokenok" in updated["Location"]
    row.refresh_from_db()
    assert row.value == "李四" and row.label == "临时人名改"
    StaticToken.objects.create(key="dup_name", value="甲")
    duplicate = editor_client.post("/templates/tokens/", {
        "action": "static_token_save", "key": "dup_name", "value": "乙",
    })
    assert duplicate.status_code == 302 and "msg=tokendup" in duplicate["Location"]
    StaticToken.objects.filter(key="dup_name").delete()

    response = editor_client.post("/templates/tokens/", {
        "action": "static_token_delete", "id": str(row.id),
    })
    assert response.status_code == 302
    assert "msg=tokendel" in response["Location"]
    assert not StaticToken.objects.filter(key="temp_name").exists()


def test_static_token_rejects_reserved_and_bad_values(editor_client, db):
    cases = [
        ({"key": "title", "value": "x"}, "tokenscope"),
        ({"key": "i_custom", "value": "x"}, "tokenscope"),
        ({"key": "Bad Key", "value": "x"}, "tokenkey"),
        ({"key": "ok_name", "value": "含{大括号}"}, "tokenbrace"),
    ]
    for payload, expected in cases:
        response = editor_client.post(
            "/templates/tokens/", {"action": "static_token_save", "enabled": "1", **payload})
        assert response.status_code == 302
        assert "msg=%s" % expected in response["Location"], payload
    assert not StaticToken.objects.filter(key="ok_name").exists()


def test_rundown_fills_linked_doc_tokens(editor_client, db, tmp_path):
    reporter = OAUser.objects.create(username="__cross_reporter__")
    doc = Doc.objects.create(
        title="稿件原标题", content="<p>正文</p>",
        reporter_id=reporter.id, platform_id="standard", status=1,
        play_at=datetime(2026, 11, 2), submitted_at=datetime(2026, 11, 1),
    )
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 2), title="今日要闻串联单", colname="今日要闻",
        create_time=datetime(2026, 11, 1, 18, 0),
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, item_type=0, doc_id=doc.id,
        title="条目名", reporter="条目记者",
    )

    document = Document()
    document.add_paragraph("关联稿件：{doc_count} 篇 / {doc_reporters}")
    table = document.add_table(rows=1, cols=3)
    table.cell(0, 0).text = "{i_seq}"
    table.cell(0, 1).text = "{i_title}"
    table.cell(0, 2).text = "{i_doc_title}"
    path = tmp_path / "cross.docx"
    document.save(path)

    data = rundown_docx_bytes(rundown, path=path)
    assert data is not None
    text = _docx_text(data)
    assert "关联稿件：1 篇" in text
    assert "条目名" in text
    assert "稿件原标题" in text, "串联单没有装配关联稿件令牌"


def test_token_manual_switches_group_in_one_card(editor_client, db):
    page = editor_client.get("/templates/tokens/")
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "nav-underline" in html, "令牌分组应放在卡片内页签"
    assert "节目单关联稿件" in html
    assert "公共令牌" in html

    page = editor_client.get("/templates/tokens/?group=rundown_doc")
    html = page.content.decode("utf-8")
    assert "{i_doc_title}" in html
    assert "{i_title}" not in html, "一次只展示一个分组，避免卡片堆砌"


def test_docform_items_add_doc_aliases(editor_client, db):
    from core.docform_output import _docform_items

    reporter = OAUser.objects.create(username="__docform_reporter__")
    doc = Doc.objects.create(
        title="审播稿件", content="<p>审播正文</p>",
        reporter_id=reporter.id, platform_id="standard", status=1,
        play_at=datetime(2026, 11, 2), submitted_at=datetime(2026, 11, 1),
    )
    items = _docform_items(
        {"tpl": {"titleprefix": "{type}{col}", "name": "审播单模板"}}, [doc])
    assert items[0]["{i_doc_title}"] == "审播稿件"
    assert items[0]["{i_doc_reporter}"] == "__docform_reporter__"
    assert items[0]["{i_doc_id}"] == "#%d" % doc.id
    assert items[0]["{i_doc_content}"] == "审播正文"


def test_doc_export_fills_linked_rundown_tokens(editor_client, db, media_root):
    reporter = OAUser.objects.create(username="__cross_doc__")
    doc = Doc.objects.create(
        title="稿件标题", content="<p>稿件正文</p>",
        reporter_id=reporter.id, platform_id="standard", status=1,
        play_at=datetime(2026, 11, 2), submitted_at=datetime(2026, 11, 1),
    )
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 2), title="今日要闻串联单", colname="今日要闻",
        create_time=datetime(2026, 11, 1, 18, 0),
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=3, item_type=0, doc_id=doc.id,
        title="条目名", reporter="条目记者", duration="1:20",
    )

    document = Document()
    document.add_paragraph("稿件：{doc_title}；所在串联单：{rd_count} 个")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "{i_rd_title}"
    table.cell(0, 1).text = "{i_rd_item_seq}"
    buffer = BytesIO()
    document.save(buffer)
    save_output_template("doc", "docx", "稿件跨源模板", buffer.getvalue(), "cross.docx")

    response = editor_client.get("/docs/batch/download/", {"ids": str(doc.id)})
    assert response.status_code == 200
    payload = (
        b"".join(response.streaming_content)
        if getattr(response, "streaming", False) else response.content
    )
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        data = archive.read(archive.namelist()[0])
    text = _docx_text(data)
    assert "所在串联单：1 个" in text
    assert "今日要闻串联单" in text
    assert "3" in text

    rows, summary = assemble.related_rundown_map([doc.id])
    assert rows[doc.id][0]["{i_rd_item_title}"] == "条目名"
    assert summary[doc.id]["{rd_titles}"] == "今日要闻串联单"
