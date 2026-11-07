"""外部模板上传/下载/删除与 DOCX 导出（独立 PG 测试库）。

    pytest -m integration tests/test_file_templates_integration.py
"""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from docx import Document
from openpyxl import Workbook, load_workbook

from core import rbac
from core.docx_template import build_builtin_docx
from core.http_utils import DOCX_CONTENT_TYPE
from core.models import Doc, OAUser, Rundown, RundownItem
from core.rd_common import rundown_docx_bytes
from core.template_files import template_path

pytestmark = pytest.mark.integration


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
