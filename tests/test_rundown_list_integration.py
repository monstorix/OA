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
from core.models import Doc, DocTag, FormType, OAUser, Rundown, RundownCol, RundownItem, Tag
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
    assert item.planned_duration_seconds == 125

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


def test_rundown_output_projection_prefix_duration_and_display_title(editor_client, db):
    """P0：条目保存真实展示标题；打印前缀由投影生成；时长同时记录秒数。"""
    from core import columns as column_service
    from core.rd_projection import build_items

    form_type = FormType.objects.get(code="rundown")
    form_type.title_prefix = "{type}{col}"
    form_type.save(update_fields=["title_prefix"])
    column_service.ensure_column("新闻")
    type_tag = Tag.objects.create(name="__rd_type__", kind=2)
    col_tag = Tag.objects.get(name="新闻", kind=4)
    user = OAUser.objects.first()
    doc = Doc.objects.create(
        title="投影测试稿件", submitted_at=datetime(2026, 11, 10, 9, 0),
        platform_id="standard", reporter_id=user.id if user else None,
        status=0, ver=1, row_ver=1,
    )
    DocTag.objects.create(doc_id=doc.id, tag_id=type_tag.id)
    DocTag.objects.create(doc_id=doc.id, tag_id=col_tag.id)
    rd = _make("投影测试单", date(2026, 11, 10), colname="新闻")
    added = editor_client.post("/rundown/%d/items/add-doc/" % rd.id, {"doc_id": str(doc.id)})
    assert added.status_code == 200
    item = RundownItem.objects.get(rundown_id=rd.id, doc_id=doc.id)
    assert item.title == "投影测试稿件", "入单不应把打印前缀写进业务标题"
    saved = editor_client.post(
        "/rundown/%d/items/save/" % rd.id,
        {
            "rowOrder": str(item.id),
            "rn_%d_col" % item.id: "",
            "rn_%d_title" % item.id: "投影测试稿件",
            "rn_%d_rep" % item.id: "",
            "rn_%d_dur" % item.id: "1分30秒",
            "rn_%d_src" % item.id: "",
            "rn_%d_rem" % item.id: "",
        },
    )
    assert saved.status_code == 302
    item.refresh_from_db()
    assert item.planned_duration_seconds == 90
    items = build_items(rd, rows=[{
        "id": item.id, "sortno": 1, "item_type": 0, "doc_id": doc.id,
        "colname": "", "title": item.title, "reporter": item.reporter,
        "duration": item.duration,
        "planned_duration_seconds": item.planned_duration_seconds,
        "source": item.source, "remark": item.remark,
    }])
    assert items[0]["{i_display_title}"] == "投影测试稿件"
    assert items[0]["{i_title}"] == "【__rd_type__】【新闻】投影测试稿件"
    assert items[0]["{i_duration}"] == "1:30"


def test_rundown_output_settings_status_and_owner(editor_client, db):
    """P0/P1：模板方案在输出设置维护；状态/负责人可保存并用于列表筛选。"""
    FormType.objects.create(code="rd_out_a", name="输出方案A", source="rundown")
    rd = _make("输出设置单", date(2026, 11, 11), colname="时政")
    user = OAUser.objects.get(username="__rd_list_editor__")
    resp = editor_client.post(
        "/rundown/%d/output-settings/" % rd.id, {"template_code": "rd_out_a"}
    )
    assert resp.status_code == 302
    rd.refresh_from_db()
    assert rd.template_code == "rd_out_a"
    resp = editor_client.post(
        "/rundown/%d/meta/" % rd.id,
        {"title": "输出设置单", "colname": "时政", "status": "2", "owner_id": str(user.id)},
    )
    assert resp.status_code == 302
    rd.refresh_from_db()
    assert rd.status == Rundown.STATUS_FINALIZED
    assert rd.owner_id == user.id and rd.owner_name == user.username
    assert rd.finalized_at is not None
    page = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert 'name="template_code"' in page and 'id="rdOutputSettings"' in page
    assert 'name="status"' in page and 'name="owner_id"' in page
    listing = editor_client.get("/rundown/", {"status": "2"}).content.decode("utf-8")
    assert "输出设置单" in listing and "已定稿" in listing
    listing_other = editor_client.get("/rundown/", {"status": "0"}).content.decode("utf-8")
    assert "输出设置单" not in listing_other


def test_column_service_syncs_kind4_tag(editor_client, db):
    """P1：栏目主数据与 Tag(kind=4 栏目) 同源；专栏 kind=3 保留独立语义。"""
    from core import columns as column_service

    col, created = column_service.ensure_column("栏目甲", template_code="")
    assert created and col.tag is not None and col.tag.kind == 4
    # 同名专栏（kind=3）与栏目（kind=4）允许并存
    special = Tag.objects.create(name="栏目甲", kind=3)
    assert special.kind == 3 and col.tag.kind == 4
    rd = _make("改名前单", date(2026, 11, 12), colname="栏目甲")
    item = RundownItem.objects.create(rundown_id=rd.id, sortno=1, colname="栏目甲", title="条目")
    column_service.save_column(col, name="栏目乙", sortno=3, template_code="")
    col.refresh_from_db()
    assert col.name == "栏目乙" and col.tag.name == "栏目乙"
    rd.refresh_from_db()
    item.refresh_from_db()
    assert rd.colname == "栏目乙" and item.colname == "栏目乙"
    column_service.delete_column(col)
    assert not RundownCol.objects.filter(name="栏目乙").exists()
    assert not Tag.objects.filter(name="栏目乙", kind=4).exists()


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
    assert 'class="btn-subtle theme-secondary btn-sm rd-copy"' in html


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
    from core import columns as column_service

    column_service.ensure_column("时政")
    column_service.ensure_column("专题")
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
