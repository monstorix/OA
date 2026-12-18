"""串联单全局列表：跨日期、筛选、排序、分页与按筛选导出。"""

from __future__ import annotations

import zipfile
from datetime import date, datetime
from io import BytesIO

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from docx import Document

from core import office_pdf, rbac
from core.auth import populate_session
from core.models import FormType, OAUser, Rundown, RundownCol, RundownItem
from core.output.templates import save_output_template

pytestmark = pytest.mark.integration


@pytest.fixture
def editor_client(db):
    user = OAUser.objects.create(username="__rd_list_editor__")
    rbac.set_user_group(user.id, "admin")
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, user)
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _docx_text(data: bytes) -> str:
    document = Document(BytesIO(data))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)


@pytest.fixture
def media_root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
    return tmp_path


def _custom_docx(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    document.add_paragraph("{i_seq}. {i_title}")
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


def _make(title: str, rdate: date, *, colname: str = "时政", items: int = 0) -> Rundown:
    rundown = Rundown.objects.create(
        rdate=rdate,
        title=title,
        colname=colname,
        create_time=datetime(2026, 11, 7, 8, 0),
        creator_name="张三",
    )
    for index in range(items):
        RundownItem.objects.create(
            rundown_id=rundown.id,
            sortno=index + 1,
            title="%s-条目%d" % (title, index + 1),
            reporter="李四",
            duration="1:00",
        )
    return rundown


def test_create_and_meta_store_template_code(editor_client, db):
    FormType.objects.create(code="rd_tpl_a", name="栏目A方案", source="rundown")
    response = editor_client.post("/rundown/create/", {
        "rdate": "2026-11-10", "title": "模板方案单", "colname": "栏目A",
        "template_code": "rd_tpl_a",
    })
    assert response.status_code == 302
    rundown = Rundown.objects.get(title="模板方案单")
    assert rundown.template_code == "rd_tpl_a"

    response = editor_client.post("/rundown/%d/meta/" % rundown.id, {
        "title": "模板方案单改", "colname": "栏目A", "remark": "",
        "template_code": "",
    })
    assert response.status_code == 302
    rundown.refresh_from_db()
    assert rundown.template_code == ""
    assert "name=\"template_code\"" in editor_client.get(
        "/rundown/%d/edit/" % rundown.id).content.decode("utf-8")


def test_rundown_edit_forms_meta_items_and_overrides(editor_client, db):
    from urllib.parse import parse_qs, urlparse

    from core.print_corrections import decode as decode_corrections, rundown_overrides

    rd = _make("编排表单单", date(2026, 11, 10))
    empty_title = editor_client.post(
        "/rundown/%d/meta/" % rd.id, {"title": "  ", "colname": "栏目"}
    )
    assert empty_title.status_code == 302
    rd.refresh_from_db()
    assert rd.title == "编排表单单"

    added = editor_client.post(
        "/rundown/%d/items/add/" % rd.id,
        {"title": "  ", "duration": "1分30秒", "reporter": "记者甲"},
    )
    assert added.status_code == 302
    item = RundownItem.objects.get(rundown_id=rd.id)
    assert item.title == "（未命名）" and item.duration == "1:30"

    saved = editor_client.post(
        "/rundown/%d/items/save/" % rd.id,
        {
            "rowOrder": str(item.id),
            "rn_%d_col" % item.id: "栏目乙",
            "rn_%d_title" % item.id: "条目乙",
            "rn_%d_rep" % item.id: "记者乙",
            "rn_%d_dur" % item.id: "2分5秒",
            "rn_%d_src" % item.id: "来源乙",
            "rn_%d_rem" % item.id: "备注乙",
        },
    )
    assert saved.status_code == 302
    item.refresh_from_db()
    assert item.title == "条目乙" and item.duration == "2:05"

    pdf = editor_client.post(
        "/rundown/%d/pdf/" % rd.id,
        {
            "md_title": " 临时标题 ",
            "rn_%d_title" % item.id: "临时条目",
        },
    )
    assert pdf.status_code == 302
    query = parse_qs(urlparse(pdf["Location"]).query)
    head, items = rundown_overrides(
        decode_corrections(query["ov"][0]), [item.id])
    assert head == {"title": "临时标题"}
    assert items == {str(item.id): {"title": "临时条目"}}


def test_list_is_global_and_filters_by_date_and_keyword(editor_client, db):
    old = _make("十月回顾", date(2026, 10, 1), colname="专题")
    fresh = _make("今日要闻", date(2026, 11, 7), colname="时政")

    html = editor_client.get("/rundown/").content.decode("utf-8")
    assert old.title in html and fresh.title in html, "默认列表应跨日期展示全部串联单"

    ranged = editor_client.get("/rundown/", {
        "from": "2026-11-01", "to": "2026-11-30"}).content.decode("utf-8")
    assert fresh.title in ranged and old.title not in ranged

    keyword = editor_client.get("/rundown/", {"kw": "十月"}).content.decode("utf-8")
    assert old.title in keyword and fresh.title not in keyword

    column = editor_client.get("/rundown/", {"col": "时政"}).content.decode("utf-8")
    assert fresh.title in column and old.title not in column


def test_list_sorts_by_item_count(editor_client, db):
    small = _make("少条目", date(2026, 11, 6), items=1)
    big = _make("多条目", date(2026, 11, 7), items=3)

    html = editor_client.get("/rundown/", {
        "sort": "items", "dir": "desc"}).content.decode("utf-8")
    assert html.index(big.title) < html.index(small.title)


def test_list_paginates(editor_client, db):
    for index in range(25):
        _make("批量-%02d" % index, date(2026, 11, 1))

    first = editor_client.get("/rundown/").content.decode("utf-8")
    assert "共 25 份" in first and "第 1 / 2 页" in first

    second = editor_client.get("/rundown/", {"page": "2"}).content.decode("utf-8")
    assert "第 2 / 2 页" in second
    assert "批量-24" in first and "批量-24" not in second
    assert "批量-00" in second and "批量-00" not in first


def test_export_uses_column_profile(editor_client, db, media_root):
    FormType.objects.create(code="export_news", name="导出新闻方案", source="rundown")
    save_output_template(
        "export_news", "docx", "新闻模板",
        _custom_docx("EXPORT-NEWS-TEMPLATE"), "news.docx")
    RundownCol.objects.create(name="新闻", template_code="export_news")
    rundown = _make("按栏目方案导出", date(2026, 11, 10), colname="新闻", items=1)

    response = editor_client.get("/rundown/export/", {"ids": str(rundown.id)})
    assert response.status_code == 200
    assert "EXPORT-NEWS-TEMPLATE" in _docx_text(response.content)


def test_export_follows_current_filter(editor_client, db):
    _make("范围内", date(2026, 11, 7), items=1)
    _make("范围外", date(2026, 10, 1), items=1)

    response = editor_client.get("/rundown/export/", {
        "from": "2026-11-01", "to": "2026-11-30"})
    assert response.status_code == 200
    text = _docx_text(response.content)
    assert "范围内-条目1" in text
    assert "范围外-条目1" not in text

    all_rows = editor_client.get("/rundown/export/", {"filtered": "1"})
    assert all_rows.status_code == 200
    with zipfile.ZipFile(BytesIO(all_rows.content)) as archive:
        combined = "\n".join(_docx_text(archive.read(name)) for name in archive.namelist())
    assert "范围内-条目1" in combined and "范围外-条目1" in combined


@pytest.mark.skipif(not office_pdf.available(), reason="LibreOffice 未安装")
def test_export_open_document_formats(editor_client, db):
    """串联单可导出 ODT / ODS；开放格式经 LibreOffice 转换。"""
    rundown = _make("开放格式", date(2026, 11, 7), items=1)

    odt = editor_client.get("/rundown/export/", {"ids": str(rundown.id), "fmt": "odt"})
    assert odt.status_code == 200
    assert odt["Content-Type"] == "application/vnd.oasis.opendocument.text"
    assert odt.content[:2] == b"PK", "ODT 应为 ZIP 容器"

    ods = editor_client.get("/rundown/%d/xlsx/" % rundown.id, {"fmt": "ods"})
    assert ods.status_code == 200
    assert ods["Content-Type"] == "application/vnd.oasis.opendocument.spreadsheet"
    assert ods.content[:2] == b"PK", "ODS 应为 ZIP 容器"

    second = _make("开放格式二", date(2026, 11, 8), items=1)
    batch = editor_client.get("/rundown/export/", {
        "ids": "%d,%d" % (rundown.id, second.id), "fmt": "odt"})
    assert batch.status_code == 200
    with zipfile.ZipFile(BytesIO(batch.content)) as archive:
        names = archive.namelist()
        assert len(names) == 2 and all(name.endswith(".odt") for name in names)
        assert archive.read(names[0])[:2] == b"PK"


@pytest.mark.skipif(not office_pdf.available(), reason="LibreOffice 未安装")
def test_export_merge_into_one_document(editor_client, db):
    """多份串联单可合并为一篇，支持 DOCX/ODT 下载与 PDF 承载页打印。"""
    first = _make("合并甲", date(2026, 11, 7), items=1)
    second = _make("合并乙", date(2026, 11, 8), items=1)
    ids = "%d,%d" % (first.id, second.id)

    response = editor_client.get("/rundown/export/", {"ids": ids, "merge": "1"})
    assert response.status_code == 200
    assert response["Content-Type"].endswith("wordprocessingml.document")
    text = _docx_text(response.content)
    assert "合并甲-条目1" in text and "合并乙-条目1" in text

    odt = editor_client.get(
        "/rundown/export/", {"ids": ids, "merge": "1", "fmt": "odt"})
    assert odt.status_code == 200
    assert odt["Content-Type"] == "application/vnd.oasis.opendocument.text"
    assert odt.content[:2] == b"PK"

    stage = editor_client.get(
        "/rundown/export/", {"ids": ids, "merge": "1", "fmt": "pdf"})
    assert stage.status_code == 200
    assert 'data-url="/rundown/export/' in stage.content.decode("utf-8")

    raw = editor_client.get(
        "/rundown/export/", {"ids": ids, "merge": "1", "fmt": "pdf", "raw": "1"})
    assert raw.status_code == 200
    assert raw.content[:4] == b"%PDF"


def test_batch_actions_appear_only_with_selection(editor_client, db):
    """与稿件库对齐：勾选后出现批量条，表头有全选框，搜索在排序器旁。"""
    _make("常驻批量", date(2026, 11, 7))
    html = editor_client.get("/rundown/").content.decode("utf-8")
    assert html.count('id="rdBar"') == 1
    assert 'class="card card-body d-none mb-3" id="rdBar"' in html, "批量条应默认隐藏"
    assert "导出筛选结果" in html
    assert "合并为一篇" in html
    assert 'id="rdMergeDocx"' in html and 'id="rdMergePdf"' in html
    assert 'id="rdBatchActions"' not in html, "批量动作不应再拆成第二个区域"
    assert 'id="rdBatchBtn"' not in html
    assert "退出批量" not in html
    assert 'id="rxFrom"' not in html, "批量条不应重复实现日期筛选"
    assert 'id="rdAll"' in html, "表头缺全选框"
    assert 'placeholder="搜索标题 / 栏目"' in html, "搜索框应在表头排序器旁"
    assert 'class="check rd-sel"' in html
    assert 'id="rdExportWord"' in html and 'id="rdFmt"' not in html
    assert 'id="rdBlank"' not in html and 'id="rdMerge"' not in html
    assert 'class="btn-outline theme-secondary btn-sm rd-copy"' in html


def test_copy_program_returns_plain_text(editor_client, db):
    """复制节目单只返回单份纯文本，不进入批量导出。"""
    rundown = _make("可复制节目单", date(2026, 11, 7), colname="时政", items=2)
    data = editor_client.get("/rundown/%d/text/" % rundown.id).json()
    assert data["ok"] is True
    assert data["title"] == rundown.title
    assert "可复制节目单-条目1" in data["text"]
    assert "可复制节目单-条目2" in data["text"]


def test_append_options_support_filters(editor_client, db):
    """“加入串联单”候选支持关键字 / 日期 / 栏目筛选，默认最近 50 份。"""
    _make("近单", date(2026, 11, 7), colname="时政", items=2)
    _make("旧单", date(2026, 10, 1), colname="专题")

    data = editor_client.get("/rundown/options/").json()
    assert [item["title"] for item in data["items"]] == ["近单", "旧单"]
    assert data["items"][0]["rdate"] == "2026-11-07"
    assert data["items"][0]["items"] == 2
    assert "时政" in data["columns"]

    ranged = editor_client.get("/rundown/options/", {
        "from": "2026-11-01", "to": "2026-11-30"}).json()
    assert [item["title"] for item in ranged["items"]] == ["近单"]

    column = editor_client.get("/rundown/options/", {"col": "专题"}).json()
    assert [item["title"] for item in column["items"]] == ["旧单"]

    keyword = editor_client.get("/rundown/options/", {"kw": "近"}).json()
    assert [item["title"] for item in keyword["items"]] == ["近单"]


def test_edit_returns_to_filtered_list(editor_client, db):
    rundown = _make("返回筛选", date(2026, 11, 7))
    next_url = "/rundown/?sort=id&dir=asc&page=2"
    escaped = next_url.replace("&", "&amp;")
    html = editor_client.get(
        "/rundown/%d/edit/" % rundown.id, {"next": next_url}).content.decode("utf-8")
    assert 'href="%s"' % escaped in html
    assert 'name="next" value="%s"' % escaped in html
