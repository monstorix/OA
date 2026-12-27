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
from core.models import (
    Doc, DocTag, FormType, OAUser, Rundown, RundownCol, RundownItem,
    RundownSnapshot, Tag,
)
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
    page_before = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert 'name="template_code"' in page_before and 'id="rdOutputSettings"' in page_before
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
    assert 'id="rdOutputPanel"' in page and "历史版本" in page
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
    # 有引用时删除改为停用（默认值 6）：保留主数据与 Tag，历史单据/稿件仍可展示
    outcome = column_service.delete_column(col)
    assert outcome == "disabled"
    col.refresh_from_db()
    assert col.enabled is False and col.name == "栏目乙"
    assert Tag.objects.filter(name="栏目乙", kind=4).exists()
    # 完全未引用的空栏目才物理删除并清理同名 Tag
    empty, _ = column_service.ensure_column("空栏目", template_code="")
    assert column_service.delete_column(empty) == "deleted"
    assert not RundownCol.objects.filter(name="空栏目").exists()
    assert not Tag.objects.filter(name="空栏目", kind=4).exists()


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


def _row_payload(item: RundownItem, **overrides) -> dict:
    payload = {
        "rn_%d_col" % item.id: item.colname or "",
        "rn_%d_title" % item.id: item.title or "",
        "rn_%d_rep" % item.id: item.reporter or "",
        "rn_%d_dur" % item.id: item.duration or "",
        "rn_%d_src" % item.id: item.source or "",
        "rn_%d_rem" % item.id: item.remark or "",
    }
    payload.update(overrides)
    return payload


def test_rundown_pick_multidim_filters_and_batch_add(editor_client, db):
    """P2：拣选支持标签/栏目/记者/日期筛选与已在其他单提示，多选批量加入并允许确认重复。"""
    from core import columns as column_service

    column_service.ensure_column("新闻")
    col_tag = Tag.objects.get(name="新闻", kind=4)
    type_tag = Tag.objects.create(name="__pick_type__", kind=2)
    rep_user = OAUser.objects.create(username="__pick_rep__")
    other_rep = OAUser.objects.create(username="__other_rep__")
    doc1 = Doc.objects.create(
        title="筛选甲", submitted_at=datetime(2026, 11, 10, 9, 0),
        platform_id="standard", reporter_id=rep_user.id, status=1, ver=1, row_ver=1,
    )
    DocTag.objects.create(doc_id=doc1.id, tag_id=col_tag.id)
    DocTag.objects.create(doc_id=doc1.id, tag_id=type_tag.id)
    doc2 = Doc.objects.create(
        title="筛选乙", submitted_at=datetime(2026, 11, 12, 9, 0),
        platform_id="standard", reporter_id=other_rep.id, status=0, ver=1, row_ver=1,
    )
    rd = _make("拣选目标单", date(2026, 11, 11), colname="新闻")
    other_rd = _make("其他单", date(2026, 11, 9), colname="新闻")
    RundownItem.objects.create(
        rundown_id=other_rd.id, sortno=1, item_type=0, doc_id=doc1.id, title="旧条目"
    )

    by_tag = editor_client.get("/rundown/pick/", {"rd": rd.id, "tag": col_tag.id}).json()
    tag_ids = [item["id"] for item in by_tag["items"]]
    assert doc1.id in tag_ids and doc2.id not in tag_ids
    item1 = next(item for item in by_tag["items"] if item["id"] == doc1.id)
    assert item1["other_rundowns"][0]["id"] == other_rd.id
    assert item1["tags"] and item1["tags"][0]["name"] in ("新闻", "__pick_type__")

    by_col = editor_client.get("/rundown/pick/", {"rd": rd.id, "col": "新闻"}).json()
    assert [item["id"] for item in by_col["items"]] == [doc1.id]

    by_rep = editor_client.get("/rundown/pick/", {"rd": rd.id, "rep": "__pick_rep__"}).json()
    assert [item["id"] for item in by_rep["items"]] == [doc1.id]

    by_date = editor_client.get("/rundown/pick/", {
        "rd": rd.id, "from": "2026-11-11", "to": "2026-11-30"}).json()
    assert [item["id"] for item in by_date["items"]] == [doc2.id]

    added = editor_client.post("/rundown/%d/items/add-docs/" % rd.id, {
        "doc_ids": "%d,%d" % (doc1.id, doc2.id), "colname": "新闻",
    }).json()
    assert added["ok"] and added["added"] == 2
    assert added["added_ids"] == [doc1.id, doc2.id]
    items = list(RundownItem.objects.filter(rundown_id=rd.id).order_by("sortno"))
    assert [item.doc_id for item in items] == [doc1.id, doc2.id]
    assert all(item.colname == "新闻" for item in items)
    assert items[0].doc_title_snapshot == "筛选甲"
    assert items[0].doc_reporter_snapshot == "__pick_rep__"
    assert items[0].doc_ver_snapshot == 1

    dup = editor_client.post("/rundown/%d/items/add-docs/" % rd.id, {
        "doc_ids": str(doc1.id), "rd_version": str(added["version"]),
    }).json()
    assert dup["added"] == 0 and dup["duplicated_ids"] == [doc1.id]

    forced = editor_client.post("/rundown/%d/items/add-docs/" % rd.id, {
        "doc_ids": str(doc1.id), "allow_dup": "1",
        "rd_version": str(added["version"]),
    }).json()
    assert forced["ok"] and forced["added"] == 1
    assert RundownItem.objects.filter(rundown_id=rd.id, doc_id=doc1.id).count() == 2


def test_rundown_doc_change_detection_and_sync(editor_client, db):
    """P2：稿件改题/改记者/改状态会提示并可同步；人工改过的标题保留。"""
    rep1 = OAUser.objects.create(username="__sync_rep1__")
    rep2 = OAUser.objects.create(username="__sync_rep2__")
    doc = Doc.objects.create(
        title="原始标题", submitted_at=datetime(2026, 11, 10, 9, 0),
        platform_id="standard", reporter_id=rep1.id, status=0, ver=1, row_ver=1,
    )
    doc2 = Doc.objects.create(
        title="待同步标题", submitted_at=datetime(2026, 11, 10, 10, 0),
        platform_id="standard", reporter_id=rep1.id, status=0, ver=1, row_ver=1,
    )
    rd = _make("同步单", date(2026, 11, 11))
    editor_client.post("/rundown/%d/items/add-doc/" % rd.id, {"doc_id": str(doc.id)})
    editor_client.post("/rundown/%d/items/add-doc/" % rd.id, {"doc_id": str(doc2.id)})
    item = RundownItem.objects.get(rundown_id=rd.id, doc_id=doc.id)
    item2 = RundownItem.objects.get(rundown_id=rd.id, doc_id=doc2.id)
    assert item.doc_title_snapshot == "原始标题"
    assert item.doc_reporter_snapshot == "__sync_rep1__"
    page0 = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert "rd-sync-btn" not in page0

    doc.title = "新标题"
    doc.reporter_id = rep2.id
    doc.status = 1
    doc.row_ver = 2
    doc.save()
    page1 = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert "rd-sync-btn" in page1 and "稿件已更新" in page1

    # 人工改标题后再同步：标题保留、记者跟随稿件
    saved = editor_client.post(
        "/rundown/%d/items/save/" % rd.id,
        {
            "rowOrder": "%d,%d" % (item.id, item2.id),
            **_row_payload(item, **{"rn_%d_title" % item.id: "人工标题"}),
            **_row_payload(item2),
        },
    )
    assert saved.status_code == 302
    item.refresh_from_db()
    assert item.title == "人工标题"
    page2 = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert "已手工修改标题" in page2 and "rd-sync-btn" in page2

    sync = editor_client.post("/rundown/%d/items/%d/sync/" % (rd.id, item.id), {})
    assert sync.status_code == 302
    item.refresh_from_db()
    assert item.title == "人工标题"
    assert item.reporter == "__sync_rep2__"
    assert item.doc_title_snapshot == "新标题"
    assert item.doc_reporter_snapshot == "__sync_rep2__"
    assert item.doc_status_snapshot == 1
    page3 = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert "已手工修改标题" in page3 and "rd-sync-btn" not in page3

    # 批量同步：未人工改动的条目跟随稿件
    doc2.title = "待同步标题改"
    doc2.status = 1
    doc2.row_ver = 2
    doc2.save()
    page4 = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert "1 条稿件有更新" in page4
    synced = editor_client.post("/rundown/%d/items/sync-all/" % rd.id, {})
    assert synced.status_code == 302
    item2.refresh_from_db()
    assert item2.title == "待同步标题改"
    assert item2.doc_status_snapshot == 1
    page5 = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert "rd-sync-btn" not in page5


def test_rundown_version_conflict_and_column_apply(editor_client, db):
    """整单版本冲突不覆盖他人修改；栏目属于整单，设置后全部条目共用。"""
    from core import columns as column_service

    column_service.ensure_column("甲栏目")
    column_service.ensure_column("乙栏目")
    rd = _make("并发单", date(2026, 11, 11), colname="甲栏目")
    item1 = RundownItem.objects.create(
        rundown_id=rd.id, sortno=1, title="条目一", duration="1:00"
    )
    item2 = RundownItem.objects.create(
        rundown_id=rd.id, sortno=2, title="条目二", duration="1:00"
    )
    page = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert 'name="rd_version"' in page and 'value="0"' in page
    assert 'id="rdMetaCol"' in page
    assert 'rn_%d_col' % item1.id not in page
    assert "rdBulkBar" not in page and "rd-group-head" not in page

    saved = editor_client.post(
        "/rundown/%d/items/save/" % rd.id,
        {
            "rd_version": "0",
            "rowOrder": "%d,%d" % (item1.id, item2.id),
            **_row_payload(item1),
            **_row_payload(item2),
        },
    )
    assert saved.status_code == 302
    rd.refresh_from_db()
    assert rd.version == 1

    stale = editor_client.post(
        "/rundown/%d/items/save/" % rd.id,
        {
            "rd_version": "0",
            "rowOrder": "%d,%d" % (item1.id, item2.id),
            **_row_payload(item1, **{"rn_%d_title" % item1.id: "覆盖标题"}),
            **_row_payload(item2),
        },
    )
    assert stale.status_code == 302 and "msg=conflict" in stale["Location"]
    item1.refresh_from_db()
    assert item1.title == "条目一"

    conflict_meta = editor_client.post(
        "/rundown/%d/meta/" % rd.id,
        {"title": "并发改标题", "colname": "", "rd_version": "0"},
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
    )
    assert conflict_meta.status_code == 409
    rd.refresh_from_db()
    assert rd.title == "并发单"

    applied = editor_client.post(
        "/rundown/%d/apply-col/" % rd.id,
        {
            "rd_version": str(rd.version),
            "rowOrder": "%d,%d" % (item1.id, item2.id),
            **_row_payload(item1),
            **_row_payload(item2),
            "colname": "乙栏目",
        },
    )
    assert applied.status_code == 302
    item1.refresh_from_db()
    item2.refresh_from_db()
    rd.refresh_from_db()
    assert rd.column_id and rd.column.name == "乙栏目" and rd.colname == "乙栏目"
    assert item1.colname == "乙栏目" and item2.colname == "乙栏目"
    assert rd.version == 2


def test_rundown_single_column_page_and_append_docs_options(editor_client, db):
    """编排页以稿件为中心：无条目级栏目/批量/分组；追加稿件沿用整单栏目与位置。"""
    from core import columns as column_service

    column_service.ensure_column("新闻")
    column_service.ensure_column("专题")
    rd = _make("单栏目单", date(2026, 11, 11), colname="新闻")
    special = RundownItem.objects.create(
        rundown_id=rd.id, sortno=1, colname="专题", title="专题条目"
    )
    inherit = RundownItem.objects.create(
        rundown_id=rd.id, sortno=2, colname="", title="继承新闻条目"
    )
    grouped = editor_client.get(
        "/rundown/%d/edit/" % rd.id, {"group": "1"}
    ).content.decode("utf-8")
    # 取消分组视图与条目级栏目控件；整单只有一个栏目下拉
    assert "rd-group-head" not in grouped and "分组视图" not in grouped
    assert "rdBulkBar" not in grouped and "rd-col-colname" not in grouped
    assert "附加栏目" not in grouped and "应用到全部条目" not in grouped
    assert grouped.index('data-iid="%d"' % special.id) < grouped.index(
        'data-iid="%d"' % inherit.id
    )
    assert 'name="rowOrder" value="%d,%d"' % (special.id, inherit.id) in grouped
    assert grouped.count('id="rdMetaCol"') == 1

    doc = Doc.objects.create(
        title="追加稿", submitted_at=datetime(2026, 11, 10, 9, 0),
        platform_id="standard", status=0, ver=1, row_ver=1,
    )
    resp = editor_client.post("/rundown/append-docs/", {
        "rd": str(rd.id), "ids": str(doc.id),
        "colname": "专题", "position": "top",
    })
    assert resp.status_code == 200 and resp.json()["added"] == 1
    items = list(RundownItem.objects.filter(rundown_id=rd.id).order_by("sortno", "id"))
    assert items[0].doc_id == doc.id
    # 追加稿件忽略客户端栏目参数，沿用整单栏目「新闻」
    assert items[0].colname == "新闻"
    assert items[0].doc_title_snapshot == "追加稿"
    assert [item.id for item in items[1:]] == [special.id, inherit.id]


def test_rundown_edit_moves_source_remark_to_extra_dialog(editor_client, db):
    """来源/备注从编单主表移出，通过「打印补充」弹窗维护；主表保存不误清空。"""
    rd = _make("打印补充单", date(2026, 11, 11))
    item = RundownItem.objects.create(
        rundown_id=rd.id, sortno=1, title="条目", reporter="记者",
        duration="1:00", source="旧来源", remark="旧备注",
    )
    html = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert 'aria-label="来源"' not in html
    assert 'aria-label="备注"' not in html
    assert "打印补充" in html and 'id="rdExtraDialog"' in html
    assert 'name="rn_%d_src"' % item.id in html
    assert 'name="rn_%d_rem"' % item.id in html

    saved = editor_client.post("/rundown/%d/items/save/" % rd.id, {
        "rowOrder": str(item.id),
        "rn_%d_col" % item.id: "",
        "rn_%d_title" % item.id: "条目改",
        "rn_%d_rep" % item.id: "记者",
        "rn_%d_dur" % item.id: "1:30",
    })
    assert saved.status_code == 302
    item.refresh_from_db()
    assert item.title == "条目改"
    assert item.source == "旧来源" and item.remark == "旧备注"

    extra = editor_client.post("/rundown/%d/items/extra/" % rd.id, {
        "rowOrder": str(item.id),
        "rn_%d_col" % item.id: "",
        "rn_%d_title" % item.id: "条目改",
        "rn_%d_rep" % item.id: "记者",
        "rn_%d_dur" % item.id: "1:30",
        "extra_item_id": str(item.id),
        "extra_source": "新媒体",
        "extra_remark": "手抄提示",
    })
    assert extra.status_code == 302
    item.refresh_from_db()
    assert item.source == "新媒体" and item.remark == "手抄提示"

    from openpyxl import load_workbook

    xlsx = editor_client.get("/rundown/%d/xlsx/" % rd.id)
    assert xlsx.status_code == 200
    sheet = load_workbook(BytesIO(xlsx.content)).active
    headers = [cell.value for cell in sheet[3]]
    assert "来源" in headers and "备注" in headers


def test_rundown_output_binding_resolution_and_mirror(editor_client, db):
    """P3：OutputBinding 支持栏目/单份/全局三层覆盖，并镜像旧 template_code 字段。"""
    from core import columns as column_service, output_bindings, rd_templates

    FormType.objects.create(code="rd_bind_a", name="绑定方案A", source="rundown")
    FormType.objects.create(code="rd_bind_b", name="绑定方案B", source="rundown")
    col, _ = column_service.ensure_column("绑定栏目", template_code="rd_bind_a")
    rd = _make("绑定单", date(2026, 11, 11), colname="绑定栏目")
    assert rd_templates.profile_code_for(rd) == "rd_bind_a"
    col_binding = output_bindings.get_column_binding(col)
    assert col_binding is not None and col_binding.profile_code == "rd_bind_a"

    resp = editor_client.post(
        "/rundown/%d/output-settings/" % rd.id,
        {"template_code": "rd_bind_b", "rd_version": str(rd.version)},
    )
    assert resp.status_code == 302
    rd.refresh_from_db()
    assert rd.template_code == "rd_bind_b"
    rd_binding = output_bindings.get_rundown_binding(rd)
    assert rd_binding is not None and rd_binding.profile_code == "rd_bind_b"
    assert rd_templates.profile_code_for(rd) == "rd_bind_b"

    cleared = editor_client.post(
        "/rundown/%d/output-settings/" % rd.id,
        {"template_code": "", "rd_version": str(rd.version)},
    )
    assert cleared.status_code == 302
    rd.refresh_from_db()
    assert rd.template_code == ""
    assert output_bindings.get_rundown_binding(rd) is None
    assert rd_templates.profile_code_for(rd) == "rd_bind_a"

    output_bindings.set_global_binding("rd_bind_b")
    assert rd_templates.profile_code_for(rd) == "rd_bind_a", "栏目绑定优先于全局绑定"
    empty = _make("全局回退单", date(2026, 11, 12), colname="不存在的栏目")
    assert rd_templates.profile_code_for(empty) == "rd_bind_b"


def test_rundown_finalize_lock_snapshot_and_restore(editor_client, db, media_root):
    """P3：定稿自动锁定并冻结快照；锁定阻止内容编辑；解锁/重锁留痕；按快照导出旧内容。"""
    rd = _make("定稿锁定单", date(2026, 11, 11))
    item = RundownItem.objects.create(
        rundown_id=rd.id, sortno=1, title="定稿条目", reporter="记者", duration="1:00"
    )
    finalized = editor_client.post("/rundown/%d/meta/" % rd.id, {
        "title": "定稿锁定单", "colname": "时政", "remark": "",
        "status": "2", "rd_version": str(rd.version),
    })
    assert finalized.status_code == 302
    rd.refresh_from_db()
    assert rd.status == Rundown.STATUS_FINALIZED and rd.locked is True
    assert rd.finalized_at is not None
    snapshots = list(RundownSnapshot.objects.filter(rundown_id=rd.id))
    assert len(snapshots) == 1 and snapshots[0].kind == "final"
    assert snapshots[0].version == rd.version
    snapshot = snapshots[0]

    page = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert "已定稿锁定" in page and "解锁编辑" in page
    assert "历史版本" in page and "保存当前版本" in page

    blocked_save = editor_client.post("/rundown/%d/items/save/" % rd.id, {
        "rd_version": str(rd.version),
        "rowOrder": str(item.id),
        "rn_%d_col" % item.id: "",
        "rn_%d_title" % item.id: "锁定偷改",
        "rn_%d_rep" % item.id: "记者",
        "rn_%d_dur" % item.id: "2:00",
    })
    assert blocked_save.status_code == 302
    assert "msg=locked" in blocked_save["Location"]
    item.refresh_from_db()
    assert item.title == "定稿条目"

    doc = Doc.objects.create(
        title="锁定后加稿", submitted_at=datetime(2026, 11, 10, 9, 0),
        platform_id="standard", status=0, ver=1, row_ver=1,
    )
    blocked_add = editor_client.post("/rundown/%d/items/add-doc/" % rd.id, {
        "doc_id": str(doc.id), "rd_version": str(rd.version),
    })
    assert blocked_add.status_code == 423

    blocked_meta = editor_client.post("/rundown/%d/meta/" % rd.id, {
        "title": "锁定偷改标题", "colname": "时政", "remark": "",
        "status": "2", "rd_version": str(rd.version),
    })
    assert blocked_meta.status_code == 302
    assert "msg=locked" in blocked_meta["Location"]
    rd.refresh_from_db()
    assert rd.title == "定稿锁定单"

    progressed = editor_client.post("/rundown/%d/meta/" % rd.id, {
        "title": "定稿锁定单", "colname": "时政", "remark": "",
        "status": "3", "rd_version": str(rd.version),
    })
    assert progressed.status_code == 302
    rd.refresh_from_db()
    assert rd.status == Rundown.STATUS_BROADCAST and rd.locked is True

    unlocked = editor_client.post("/rundown/%d/unlock/" % rd.id, {
        "rd_version": str(rd.version),
    })
    assert unlocked.status_code == 302
    rd.refresh_from_db()
    assert rd.locked is False and rd.unlocked_at is not None
    assert rd.unlocked_by_name == "__rd_list_editor__"

    saved = editor_client.post("/rundown/%d/items/save/" % rd.id, {
        "rd_version": str(rd.version),
        "rowOrder": str(item.id),
        "rn_%d_col" % item.id: "",
        "rn_%d_title" % item.id: "解锁后改",
        "rn_%d_rep" % item.id: "记者",
        "rn_%d_dur" % item.id: "1:00",
    })
    assert saved.status_code == 302
    item.refresh_from_db()
    assert item.title == "解锁后改"

    old_export = editor_client.get("/rundown/export/", {
        "ids": str(rd.id), "snapshot": str(snapshot.id)})
    assert old_export.status_code == 200
    old_text = _docx_text(old_export.content)
    assert "定稿条目" in old_text and "解锁后改" not in old_text
    new_export = editor_client.get("/rundown/export/", {"ids": str(rd.id)})
    assert "解锁后改" in _docx_text(new_export.content)
    old_plain = editor_client.get("/rundown/%d/text/" % rd.id, {
        "snapshot": str(snapshot.id)}).json()
    assert "定稿条目" in old_plain["text"] and "解锁后改" not in old_plain["text"]

    rd.refresh_from_db()
    relocked = editor_client.post("/rundown/%d/lock/" % rd.id, {
        "rd_version": str(rd.version),
    })
    assert relocked.status_code == 302
    rd.refresh_from_db()
    assert rd.locked is True
    snapshots = list(RundownSnapshot.objects.filter(rundown_id=rd.id).order_by("id"))
    assert len(snapshots) == 2 and snapshots[1].version == rd.version

    manual = editor_client.post("/rundown/%d/snapshots/create/" % rd.id, {
        "kind": "manual"})
    assert manual.status_code == 302
    assert RundownSnapshot.objects.filter(
        rundown_id=rd.id, kind="manual").count() == 1


def test_rundown_unified_save_and_explicit_finalize(editor_client, db):
    """体验重构 A/F：统一保存条目与节目单信息；定稿改为显式动作并确认锁定。"""
    rd = _make("统一保存单", date(2026, 11, 11))
    user = OAUser.objects.get(username="__rd_list_editor__")
    item = RundownItem.objects.create(
        rundown_id=rd.id, sortno=1, title="旧标题", reporter="记者", duration="1:00"
    )
    saved = editor_client.post("/rundown/%d/items/save/" % rd.id, {
        "rd_version": str(rd.version),
        "rowOrder": str(item.id),
        "rn_%d_col" % item.id: "",
        "rn_%d_title" % item.id: "新标题",
        "rn_%d_rep" % item.id: "新记者",
        "rn_%d_dur" % item.id: "1:30",
        "md_title": "统一保存单改",
        "md_colname": "时政",
        "md_status": "1",
        "md_owner_id": str(user.id),
        "md_remark": "统一保存备注",
    })
    assert saved.status_code == 302 and "msg=saved" in saved["Location"]
    rd.refresh_from_db()
    item.refresh_from_db()
    assert rd.title == "统一保存单改" and rd.status == Rundown.STATUS_EDITING
    assert rd.owner_id == user.id and rd.remark == "统一保存备注"
    assert item.title == "新标题" and item.reporter == "新记者"
    assert item.planned_duration_seconds == 90
    assert rd.locked is False

    page = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert 'id="rdFinalizeBtn"' in page and "定稿并锁定" in page
    assert 'id="rdFinalizeFlag"' in page
    assert 'id="rdSaveState"' in page and ">已保存<" in page

    finalized = editor_client.post("/rundown/%d/items/save/" % rd.id, {
        "rd_version": str(rd.version),
        "rowOrder": str(item.id),
        "rn_%d_col" % item.id: "",
        "rn_%d_title" % item.id: "新标题",
        "rn_%d_rep" % item.id: "新记者",
        "rn_%d_dur" % item.id: "1:30",
        "md_title": "统一保存单改",
        "md_colname": "时政",
        "md_status": "1",
        "md_owner_id": str(user.id),
        "md_remark": "统一保存备注",
        "finalize": "1",
    })
    assert finalized.status_code == 302 and "msg=finalized" in finalized["Location"]
    rd.refresh_from_db()
    assert rd.status == Rundown.STATUS_FINALIZED and rd.locked is True
    assert rd.finalized_at is not None and rd.finalized_by_name == "__rd_list_editor__"
    assert RundownSnapshot.objects.filter(
        rundown_id=rd.id, kind="final").count() == 1

    locked_page = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert "查看历史版本" in locked_page and "更新状态" in locked_page
    assert 'id="rdFinalizeBtn"' not in locked_page

    progressed = editor_client.post("/rundown/%d/items/save/" % rd.id, {
        "rd_version": str(rd.version),
        "md_title": "统一保存单改",
        "md_colname": "时政",
        "md_owner_id": str(user.id),
        "md_remark": "统一保存备注",
        "md_status": "3",
    })
    assert progressed.status_code == 302 and "msg=saved" in progressed["Location"]
    rd.refresh_from_db()
    assert rd.status == Rundown.STATUS_BROADCAST and rd.locked is True


def test_docs_list_filter_by_rundown_linkage(editor_client, db):
    """P2：稿件库可按是否已入串联单筛选。"""
    linked = Doc.objects.create(
        title="已关联稿", submitted_at=datetime(2026, 11, 10, 9, 0),
        platform_id="standard", status=0, ver=1, row_ver=1,
    )
    unlinked = Doc.objects.create(
        title="未关联稿", submitted_at=datetime(2026, 11, 10, 10, 0),
        platform_id="standard", status=0, ver=1, row_ver=1,
    )
    rd = _make("关联单", date(2026, 11, 11))
    RundownItem.objects.create(
        rundown_id=rd.id, sortno=1, item_type=0, doc_id=linked.id, title="已关联稿"
    )
    html_in = editor_client.get("/docs/", {"rd": "1"}).content.decode("utf-8")
    assert "已关联稿" in html_in and "未关联稿" not in html_in
    html_out = editor_client.get("/docs/", {"rd": "0"}).content.decode("utf-8")
    assert "未关联稿" in html_out and "已关联稿" not in html_out
