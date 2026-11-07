"""外部模板上传/下载/删除与 DOCX 导出（独立 PG 测试库）。

    pytest -m integration tests/test_file_templates_integration.py
"""

from __future__ import annotations

import shutil
from datetime import date, datetime
from io import BytesIO

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from docx import Document
from docx.oxml.ns import qn
from openpyxl import Workbook, load_workbook

from core import rbac
from core.docx_template import build_builtin_docx
from core.http_utils import DOCX_CONTENT_TYPE, PDF_CONTENT_TYPE
from core.models import Doc, OAUser, Rundown, RundownItem
from core.rd_common import rundown_docx_bytes
from core.template_files import template_path

pytestmark = pytest.mark.integration

PDF_READY = bool(shutil.which("libreoffice") or shutil.which("soffice"))
pdf_test = pytest.mark.skipif(not PDF_READY, reason="LibreOffice 未安装")


def _session_client(uid: int, group: str = "") -> Client:
    if group:
        rbac.set_user_group(uid, group)
    rbac.bust_cache()
    store = SessionStore()
    store["uid"] = uid
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


@pytest.fixture
def editor_client(db):
    user = OAUser.objects.create(username="__tpl_editor__")
    return _session_client(user.id, "admin")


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


def test_file_template_page_switches_format(editor_client):
    for fmt, label in (("docx", "Word (.docx)"), ("xlsx", "Excel (.xlsx)")):
        response = editor_client.get("/templates/?doc=rundown&path=file&fmt=%s" % fmt)
        assert response.status_code == 200
        html = response.content.decode("utf-8")
        assert "文件模板" in html
        assert label in html
        assert "{i_title}" in html


def test_upload_and_download_docx(editor_client, media_root):
    data = build_builtin_docx("rundown")
    upload = SimpleUploadedFile(
        "rundown.docx", data, content_type=DOCX_CONTENT_TYPE
    )
    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_upload", "kind": "rundown", "fmt": "docx", "file": upload},
    )
    assert response.status_code == 302
    assert "msg=fileok" in response["Location"]
    assert template_path("rundown", "docx").exists(), "上传后模板文件未落盘"

    download = editor_client.get(
        "/templates/?doc=rundown&path=file&fmt=docx&download=current-docx-rundown")
    assert download.status_code == 200
    assert download["Content-Type"] == DOCX_CONTENT_TYPE
    assert download.content[:2] == b"PK"
    assert "filename*=UTF-8" in download["Content-Disposition"]


def test_upload_rejects_broken_docx(editor_client, media_root):
    upload = SimpleUploadedFile("bad.docx", b"not a docx", content_type=DOCX_CONTENT_TYPE)
    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_upload", "kind": "rundown", "fmt": "docx", "file": upload},
    )
    assert response.status_code == 302
    assert "msg=filebad" in response["Location"]
    assert not template_path("rundown", "docx").exists()


def test_upload_rejects_wrong_extension(editor_client, media_root):
    upload = SimpleUploadedFile("template.xlsx", b"PK", content_type="application/octet-stream")
    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_upload", "kind": "rundown", "fmt": "docx", "file": upload},
    )
    assert response.status_code == 302
    assert "msg=filetype" in response["Location"]


def test_builtin_downloads_for_both_formats(editor_client, media_root):
    for fmt in ("docx", "xlsx"):
        response = editor_client.get(
            "/templates/?doc=docform&path=file&fmt=%s&download=builtin-%s-docform" % (fmt, fmt))
        assert response.status_code == 200
        assert response.content[:2] == b"PK", "%s 内置模板不是 ZIP 容器" % fmt


def test_trial_fill_uses_sample_data(editor_client, media_root):
    response = editor_client.get(
        "/templates/?doc=rundown&path=file&fmt=docx&download=test-docx-rundown")
    assert response.status_code == 200
    assert response["Content-Type"] == DOCX_CONTENT_TYPE
    text = _docx_text(response.content)
    assert "县城新区正式通车" in text, "试用填充没有写入示例数据"
    assert "{i_title}" not in text, "试用填充后仍残留条目令牌"


def test_delete_template_falls_back_to_builtin(editor_client, media_root):
    path = template_path("rundown", "docx")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_builtin_docx("rundown"))

    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_delete", "kind": "rundown", "fmt": "docx"})
    assert response.status_code == 302
    assert "msg=filedel" in response["Location"]
    assert not path.exists()

    download = editor_client.get(
        "/templates/?doc=rundown&path=file&fmt=docx&download=current-docx-rundown")
    assert download.status_code == 302
    assert "msg=nofile" in download["Location"]


def test_rundown_docx_bytes_prefers_external_template(db, media_root):
    path = template_path("rundown", "docx")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_builtin_docx("rundown"))

    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="今日要闻", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="县城新区正式通车",
        reporter="李四", duration="1:20", source="本台",
    )

    data = rundown_docx_bytes(rundown)
    assert data is not None, "有外部模板时未生成 DOCX"
    text = _docx_text(data)
    assert "县城新区正式通车" in text
    assert "2026-11-07" in text
    assert "今日要闻" in text


def test_rundown_docx_bytes_without_template_returns_none(db, media_root):
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), create_time=datetime(2026, 11, 7, 8, 0))
    assert rundown_docx_bytes(rundown) is None


@pdf_test
def test_rundown_pdf_endpoint(editor_client, db, media_root):
    """无外部 Word 模板时，PDF 回退内置串联单版式。"""
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="今日要闻", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="县城新区正式通车",
        reporter="李四", duration="1:20", source="本台",
    )

    response = editor_client.get("/rundown/%d/pdf/" % rundown.id)
    assert response.status_code == 200
    assert response["Content-Type"] == PDF_CONTENT_TYPE
    assert "inline" in response["Content-Disposition"]
    assert response.content.startswith(b"%PDF")


def test_docform_docx_endpoint(editor_client, db, media_root):
    reporter = OAUser.objects.create(username="__docform_reporter__")
    doc = Doc.objects.create(
        DocTitle="县城新区正式通车", DocContent="<p>今天正式通车。</p>",
        Reporter=reporter.id, type=0, status=1, DocData=datetime(2026, 11, 5),
    )

    response = editor_client.get("/docform/docx/", {"ids": str(doc.id)})
    assert response.status_code == 200
    assert response["Content-Type"] == DOCX_CONTENT_TYPE
    text = _docx_text(response.content)
    assert "县城新区正式通车" in text
    assert "__docform_reporter__" in text


@pdf_test
def test_docform_pdf_endpoint(editor_client, db, media_root):
    reporter = OAUser.objects.create(username="__pdf_reporter__")
    doc = Doc.objects.create(
        DocTitle="县城新区正式通车", DocContent="<p>今天正式通车。</p>",
        Reporter=reporter.id, type=0, status=1, DocData=datetime(2026, 11, 5),
    )

    response = editor_client.get("/docform/pdf/", {"ids": str(doc.id)})
    assert response.status_code == 200
    assert response["Content-Type"] == PDF_CONTENT_TYPE
    assert "inline" in response["Content-Disposition"]
    assert response.content.startswith(b"%PDF")


@pdf_test
def test_template_trial_pdf_preview(editor_client, db, media_root):
    """模板工作台的「试用 PDF 预览」不读取真实库，直接生成示例 PDF。"""
    response = editor_client.get("/templates/", {
        "doc": "docform", "path": "file", "fmt": "docx",
        "download": "testpdf-docx-docform",
    })
    assert response.status_code == 200
    assert response["Content-Type"] == PDF_CONTENT_TYPE
    assert response.content.startswith(b"%PDF")


def test_docform_docx_dual_slot_template(editor_client, db, media_root):
    """A5 对切 DOCX：同表左右两槽，三篇输出两页，空槽清空令牌。"""
    document = Document()
    table = document.add_table(rows=2, cols=5)
    table.cell(0, 0).text = "{i_title_full}"
    table.cell(0, 2).text = ""  # 空列作为左右槽位分隔
    table.cell(0, 3).text = "{i_title_full}"
    table.cell(1, 0).text = "{i_reporter}"
    table.cell(1, 3).text = "{i_reporter}"

    path = template_path("docform", "docx")
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(path)

    reporter = OAUser.objects.create(username="__dual_docx__")
    docs = [
        Doc.objects.create(
            DocTitle=title, DocContent="<p>x</p>", Reporter=reporter.id,
            type=0, status=1, DocData=datetime(2026, 11, 5),
        )
        for title in ("双排一", "双排二", "双排三")
    ]

    response = editor_client.get(
        "/docform/docx/", {"ids": ",".join(str(doc.id) for doc in docs)})
    assert response.status_code == 200
    assert response["Content-Type"] == DOCX_CONTENT_TYPE
    result = Document(BytesIO(response.content))
    assert len(result.tables) == 2, "三篇 A5 双槽 DOCX 应输出两页"

    first, second = result.tables
    assert "双排一" in first.cell(0, 0).text
    assert "双排二" in first.cell(0, 3).text
    assert "双排三" in second.cell(0, 0).text
    assert second.cell(0, 3).text.strip() == "", "空槽应清空而不是保留令牌"
    assert second.cell(1, 3).text.strip() == ""
    assert "{i_" not in _docx_text(response.content)

    breaks = [
        br for br in result.element.body.iter(qn("w:br"))
        if br.get(qn("w:type")) == "page"
    ]
    assert breaks, "复制页缺少分页符"


def test_docform_xlsx_form_template_with_merged_cells(editor_client, db, media_root):
    """一篇一表的表单式模板：多行令牌 + 合并单元格，不能因 MergedCell 报 500。"""
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "稿件审发签    共 {count} 篇"
    sheet.merge_cells("A1:F1")
    sheet["A2"] = "新闻标题"
    sheet["B2"] = "  {i_title_full}"
    sheet.merge_cells("B2:F2")
    sheet["A3"] = "稿件来源"
    sheet["B3"] = "{i_reporter}"
    sheet.merge_cells("B3:C3")
    sheet["D3"] = "播出时间"
    sheet["E3"] = "{i_gjdate}"
    sheet.merge_cells("E3:F3")
    sheet["A4"] = "初审"
    sheet["B4"] = "签字："
    sheet.merge_cells("B4:F4")

    path = template_path("docform", "xlsx")
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)

    reporter = OAUser.objects.create(username="__xlsx_reporter__")
    first = Doc.objects.create(
        DocTitle="头条一", DocContent="<p>一</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )
    second = Doc.objects.create(
        DocTitle="头条二", DocContent="<p>二</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 6),
    )

    response = editor_client.get(
        "/docform/xlsx/", {"ids": "%d,%d" % (first.id, second.id)})
    assert response.status_code == 200
    result = load_workbook(BytesIO(response.content))
    assert len(result.worksheets) == 2, "表单式模板应为每篇一张工作表"

    texts = []
    for ws in result.worksheets:
        texts.append("\n".join(
            str(cell.value) for row in ws.iter_rows() for cell in row
            if isinstance(cell.value, str)))
        assert len(ws.merged_cells.ranges) >= 4, "复制工作表后合并单元格丢失"
    assert "头条一" in texts[0] and "头条二" not in texts[0]
    assert "头条二" in texts[1] and "头条一" not in texts[1]
    assert "__xlsx_reporter__" in texts[0]
    assert "{i_" not in texts[0] + texts[1], "下载结果仍残留条目令牌"


def test_docform_xlsx_dual_slot_template(editor_client, db, media_root):
    """A5 对切：同表左右两个槽位，一张表放两篇，超出时复制整表。"""
    workbook = Workbook()
    sheet = workbook.active
    for column, label in ((1, "稿件审发签"), (8, "稿件审发签")):
        sheet.cell(row=1, column=column, value=label)
    for base in (1, 8):
        sheet.cell(row=2, column=base, value="新闻标题")
        sheet.cell(row=2, column=base + 1, value="{i_title_full}")
        sheet.merge_cells(
            start_row=2, start_column=base + 1, end_row=2, end_column=base + 5)
        sheet.cell(row=3, column=base, value="稿件来源")
        sheet.cell(row=3, column=base + 1, value="{i_reporter}")
        sheet.merge_cells(
            start_row=3, start_column=base + 1, end_row=3, end_column=base + 2)
        sheet.cell(row=3, column=base + 4, value="{i_gjdate}")
        sheet.merge_cells(
            start_row=3, start_column=base + 4, end_row=3, end_column=base + 5)

    path = template_path("docform", "xlsx")
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)

    reporter = OAUser.objects.create(username="__dual_reporter__")
    docs = [
        Doc.objects.create(
            DocTitle=title, DocContent="<p>x</p>", Reporter=reporter.id,
            type=0, status=1, DocData=datetime(2026, 11, 5),
        )
        for title in ("双排一", "双排二", "双排三")
    ]

    response = editor_client.get(
        "/docform/xlsx/", {"ids": ",".join(str(doc.id) for doc in docs)})
    assert response.status_code == 200
    result = load_workbook(BytesIO(response.content))
    assert len(result.worksheets) == 2, "三篇 A5 双槽模板应输出两页"

    first, second = result.worksheets
    assert "双排一" in first.cell(row=2, column=2).value
    assert "双排二" in first.cell(row=2, column=9).value
    assert "双排三" in second.cell(row=2, column=2).value
    assert "{i_" not in first.cell(row=2, column=9).value
    for ws in result.worksheets:
        assert len(ws.merged_cells.ranges) >= 4, "多槽位复制后合并单元格丢失"
        leftovers = [
            cell.value for row in ws.iter_rows() for cell in row
            if isinstance(cell.value, str) and "{i_" in cell.value
        ]
        assert leftovers == [], "双槽模板仍残留条目令牌"
