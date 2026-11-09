"""外部模板上传/下载/删除与 DOCX 导出（独立 PG 测试库）。

    pytest -m integration tests/test_file_templates_integration.py
"""

from __future__ import annotations

import base64
import shutil
import zipfile
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from docx import Document
from docx.oxml.ns import qn
from openpyxl import Workbook, load_workbook

from core import rbac
from core.output.docx import build_builtin_docx
from core.http_utils import DOCX_CONTENT_TYPE, PDF_CONTENT_TYPE
from core.models import Doc, DocReporter, OAUser, OutputTpl, Rundown, RundownItem, RundownTpl
from core.rd_output import rundown_docx_bytes
from core.output.templates import (
    delete_output_template,
    output_templates,
    resolve_template,
    resolve_template_path,
    save_output_template,
    template_path,
)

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
        response = editor_client.get("/templates/type/rundown/?fmt=%s&tab=files" % fmt)
        assert response.status_code == 200
        html = response.content.decode("utf-8")
        assert "文件模板" in html
        assert label in html
        tokens = editor_client.get(
            "/templates/type/rundown/?fmt=%s&tab=tokens&group=rundown" % fmt)
        assert tokens.status_code == 200
        assert "{i_title}" in tokens.content.decode("utf-8")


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
    tpls = list(output_templates("rundown", "docx"))
    assert len(tpls) == 1, "上传后未登记为多套模板"
    assert tpls[0].is_default, "第一套模板应自动成为默认"
    assert resolve_template_path("rundown", "docx") is not None, "上传后模板文件未落盘"

    download = editor_client.get(
        "/templates/?doc=rundown&path=file&fmt=docx&download=current-docx-rundown")
    assert download.status_code == 200
    assert download["Content-Type"] == DOCX_CONTENT_TYPE
    assert download.content[:2] == b"PK"
    assert "filename*=UTF-8" in download["Content-Disposition"]


def test_file_template_policy_upload_and_switch(editor_client, db, media_root):
    """预留行策略随上传保存，并可在工作台单独切换。"""
    upload = SimpleUploadedFile(
        "rundown.docx", build_builtin_docx("rundown"), content_type=DOCX_CONTENT_TYPE)
    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_upload", "kind": "rundown", "fmt": "docx", "file": upload,
         "reserve_policy": "trim"},
    )
    assert response.status_code == 302
    tpl = OutputTpl.objects.get(kind="rundown", fmt="docx")
    assert tpl.reserve_policy == "trim"

    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_policy", "kind": "rundown", "fmt": "docx",
         "id": str(tpl.id), "reserve_policy": "keep"},
    )
    assert response.status_code == 302
    assert "msg=policyok" in response["Location"]
    tpl.refresh_from_db()
    assert tpl.reserve_policy == "keep"


def test_upload_rejects_broken_docx(editor_client, media_root):
    upload = SimpleUploadedFile("bad.docx", b"not a docx", content_type=DOCX_CONTENT_TYPE)
    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_upload", "kind": "rundown", "fmt": "docx", "file": upload},
    )
    assert response.status_code == 302
    assert "msg=filebad" in response["Location"]
    assert not output_templates("rundown", "docx").exists()
    assert resolve_template_path("rundown", "docx") is None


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


def _upload_docx(client, name: str) -> None:
    upload = SimpleUploadedFile(
        "%s.docx" % name, build_builtin_docx("rundown"), content_type=DOCX_CONTENT_TYPE)
    client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_upload", "kind": "rundown", "fmt": "docx",
         "name": name, "file": upload},
    )


def test_multiple_templates_default_switch(editor_client, media_root):
    _upload_docx(editor_client, "A版")
    _upload_docx(editor_client, "B版")
    tpls = list(output_templates("rundown", "docx"))
    assert [t.name for t in tpls] == ["A版", "B版"]
    assert [t.is_default for t in tpls] == [True, False], "只有第一套应自动成为默认"

    second = tpls[1]
    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_default", "kind": "rundown", "fmt": "docx", "id": second.id})
    assert "msg=defaultok" in response["Location"]
    tpls = list(output_templates("rundown", "docx"))
    assert [t.name for t in tpls] == ["B版", "A版"]
    assert tpls[0].is_default and not tpls[1].is_default

    download = editor_client.get(
        "/templates/?doc=rundown&path=file&fmt=docx&download=tpl-%d" % second.id)
    assert download.status_code == 200
    assert download.content[:2] == b"PK"

    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_delete", "kind": "rundown", "fmt": "docx", "id": second.id})
    assert "msg=filedel" in response["Location"]
    remaining = list(output_templates("rundown", "docx"))
    assert [t.name for t in remaining] == ["A版"]
    assert remaining[0].is_default, "删除默认模板后应自动接替"


def test_resolve_template_priority(editor_client, media_root):
    """统一解析：指定 → 默认 → 最早 → 旧版固定文件 → None。"""
    legacy = template_path("rundown", "docx")
    assert resolve_template("rundown", "docx") is None
    legacy.write_bytes(build_builtin_docx("rundown"))
    assert resolve_template("rundown", "docx") == legacy
    legacy.unlink()

    first = save_output_template(
        "rundown", "docx", "A版", build_builtin_docx("rundown"), "a.docx")
    second = save_output_template(
        "rundown", "docx", "B版", build_builtin_docx("rundown"), "b.docx")
    assert resolve_template("rundown", "docx") == Path(first.file.path)
    assert resolve_template("rundown", "docx", second.id) == Path(second.file.path)
    assert resolve_template("rundown", "docx", 99999) == Path(first.file.path), "无效 id 应回退默认"

    other = save_output_template(
        "docform", "docx", "异类", build_builtin_docx("docform"), "c.docx")
    assert resolve_template("rundown", "docx", other.id) == Path(first.file.path), "其他单据的 id 应被忽略"

    delete_output_template(first.id)
    assert resolve_template("rundown", "docx") == Path(second.file.path)

    legacy.write_bytes(build_builtin_docx("rundown"))
    delete_output_template(second.id)
    assert resolve_template("rundown", "docx") == legacy


def test_workbench_shows_template_diagnosis(editor_client, media_root):
    """工作台展示模板体检：识别类型与预留行数。"""
    save_output_template(
        "rundown", "docx", "体检 DOCX", build_builtin_docx("rundown"), "d.docx")
    page = editor_client.get("/templates/?doc=rundown&path=file&fmt=docx")
    assert page.context["file_check"]["layout"][0]["mode"] == "list"
    assert "模板体检" in page.content.decode("utf-8")

    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "{date}"
    for row in range(2, 5):
        sheet.cell(row=row, column=1, value="{i_seq}")
        sheet.cell(row=row, column=2, value="{i_title}")
    buffer = BytesIO()
    workbook.save(buffer)
    save_output_template("rundown", "xlsx", "体检 XLSX", buffer.getvalue(), "d.xlsx")
    page = editor_client.get("/templates/?doc=rundown&path=file&fmt=xlsx")
    assert page.context["file_check"]["layout"][0]["reserved_rows"] == 3
    assert "预留 3 行" in page.content.decode("utf-8")


def test_workbench_redirects_legacy_table(editor_client, media_root):
    """旧自制表入口 302 到清理对话框，主界面只保留文件模板。"""
    RundownTpl.objects.create(name="旧版串联单")

    response = editor_client.get("/templates/?doc=rundown")
    assert response.context["active_path"] == "file"

    table = editor_client.get("/templates/?doc=rundown&path=table")
    assert table.status_code == 302
    location = table["Location"]
    assert "legacy=1" in location
    assert "msg=legacy" in location

    cleanup = editor_client.get("/templates/?doc=rundown&legacy=1")
    html = cleanup.content.decode("utf-8")
    assert "旧版自制表清理" in html
    assert "清理全部旧自制表" in html


def test_missing_template_shows_fallback_notice(editor_client, media_root):
    """默认模板文件缺失时，工作台明确提示已回退内置版式。"""
    tpl = save_output_template(
        "rundown", "docx", "会丢失的模板", build_builtin_docx("rundown"), "lost.docx")
    Path(tpl.file.path).unlink()

    response = editor_client.get("/templates/?doc=rundown&path=file&fmt=docx")
    assert response.status_code == 200
    assert response.context["file"]["missing_default"] is True
    html = response.content.decode("utf-8")
    assert "文件缺失" in html
    assert "已回退系统内置版式" in html


def test_default_output_template_drives_docform_export(editor_client, db, media_root):
    document = Document()
    document.add_paragraph("自定义模板标记")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "{i_title_full}"
    buffer = BytesIO()
    document.save(buffer)
    save_output_template("docform", "docx", "自定义", buffer.getvalue(), "custom.docx")

    reporter = OAUser.objects.create(username="__tpl_default__")
    doc = Doc.objects.create(
        DocTitle="默认模板稿件", DocContent="<p>x</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )
    response = editor_client.get("/docform/docx/", {"ids": str(doc.id)})
    assert response.status_code == 200
    text = _docx_text(response.content)
    assert "自定义模板标记" in text, "导出未使用默认的 OutputTpl"
    assert "默认模板稿件" in text


@pdf_test
def test_print_pages_prefer_template_pdf(editor_client, db, media_root):
    """有 Word 模板时打印页主入口为模板 PDF；无模板时保留网页打印。"""
    reporter = OAUser.objects.create(username="__tpl_print__")
    doc = Doc.objects.create(
        DocTitle="打印入口稿件", DocContent="<p>x</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="打印入口", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="条目", reporter="李四",
        duration="1:20", source="本台",
    )

    docform = editor_client.get("/docform/print/", {"ids": str(doc.id)})
    rundown_page = editor_client.get("/rundown/%d/print/" % rundown.id)
    assert docform.context["file_tpl_pdf"] is False
    assert rundown_page.context["file_tpl_pdf"] is False
    assert 'id="rdxPrintBtn"' in docform.content.decode("utf-8")
    assert 'id="rdPrintBtn"' in rundown_page.content.decode("utf-8")

    save_output_template("docform", "docx", "审播打印", build_builtin_docx("docform"), "p.docx")
    save_output_template("rundown", "docx", "串联打印", build_builtin_docx("rundown"), "r.docx")
    docform = editor_client.get("/docform/print/", {"ids": str(doc.id)})
    rundown_page = editor_client.get("/rundown/%d/print/" % rundown.id)
    assert docform.context["file_tpl_pdf"] is True
    assert rundown_page.context["file_tpl_pdf"] is True
    assert 'id="rdxPrintBtn"' not in docform.content.decode("utf-8")
    assert 'id="rdPrintBtn"' not in rundown_page.content.decode("utf-8")


def test_docform_print_back_keeps_filters(editor_client, db):
    """打印页返回拣选页时，筛选条件不能丢。"""
    reporter = OAUser.objects.create(username="__df_back__")
    doc = Doc.objects.create(
        DocTitle="返回筛选稿件", DocContent="<p>x</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )
    page = editor_client.get("/docform/", {
        "kw": "返回筛选", "type": "0", "gj": "2026-11-05"})
    html = page.content.decode("utf-8")
    assert 'name="kw" value="返回筛选"' in html
    assert 'name="type" value="0"' in html

    response = editor_client.get("/docform/print/", {
        "ids": str(doc.id), "kw": "返回筛选", "type": "0", "gj": "2026-11-05"})
    assert response.status_code == 200
    query = parse_qs(urlparse(response.context["back_url"]).query)
    assert query["kw"] == ["返回筛选"]
    assert query["type"] == ["0"]
    assert query["gj"] == ["2026-11-05"]
    assert query["ids"] == [str(doc.id)]


def test_print_pages_default_to_file_template_and_allow_web(editor_client, db, media_root):
    """文件模板存在时默认进入模板成品视图；可显式切回旧版网页纸面。"""
    reporter = OAUser.objects.create(username="__r3_mode__")
    doc = Doc.objects.create(
        DocTitle="输出方式稿件", DocContent="<p>x</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="输出方式", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="条目", reporter="李四",
        duration="1:20", source="本台",
    )
    save_output_template(
        "docform", "docx", "审播Word", build_builtin_docx("docform"), "df.docx")
    save_output_template(
        "rundown", "docx", "串联Word", build_builtin_docx("rundown"), "rd.docx")

    rundown_page = editor_client.get("/rundown/%d/print/" % rundown.id)
    assert rundown_page.context["output_mode"] == "docx"
    assert rundown_page.context["selected_file_tpl"]["name"] == "串联Word"
    html = rundown_page.content.decode("utf-8")
    assert 'id="outputMode"' in html
    assert 'id="rdPrintBtn"' not in html
    assert "屏幕不再模拟" in html

    rundown_web = editor_client.get(
        "/rundown/%d/print/" % rundown.id, {"out": "web"})
    assert rundown_web.context["output_mode"] == "web"
    assert 'id="rdPrintBtn"' in rundown_web.content.decode("utf-8")

    docform_page = editor_client.get("/docform/print/", {"ids": str(doc.id)})
    assert docform_page.context["output_mode"] == "docx"
    assert docform_page.context["selected_file_tpl"]["name"] == "审播Word"
    assert 'id="rdxPrintBtn"' not in docform_page.content.decode("utf-8")

    docform_web = editor_client.get(
        "/docform/print/", {"ids": str(doc.id), "out": "web"})
    assert docform_web.context["output_mode"] == "web"
    assert "rdx-page" in docform_web.content.decode("utf-8")


def test_rundown_print_explicit_web_template_overrides_file_default(
        editor_client, db, media_root):
    legacy = RundownTpl.objects.create(name="旧横版")
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="显式旧版", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="条目", reporter="李四",
        duration="1:20", source="本台",
    )
    save_output_template(
        "rundown", "docx", "串联Word", build_builtin_docx("rundown"), "rd.docx")

    page = editor_client.get(
        "/rundown/%d/print/" % rundown.id, {"tpl": legacy.id})
    assert page.context["output_mode"] == "web"
    assert page.context["tpl"]["id"] == legacy.id


def test_rundown_xlsx_uses_selected_file_template(editor_client, db, media_root):
    def make_xlsx(marker: str):
        workbook = Workbook()
        sheet = workbook.active
        sheet["A1"] = marker
        sheet["A2"] = "{i_title}"
        buffer = BytesIO()
        workbook.save(buffer)
        return save_output_template(
            "rundown", "xlsx", marker, buffer.getvalue(), marker + ".xlsx")

    make_xlsx("XLSX-A")
    second = make_xlsx("XLSX-B")
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="XLSX 选择", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="条目", reporter="李四",
        duration="1:20", source="本台",
    )

    response = editor_client.get(
        "/rundown/%d/xlsx/" % rundown.id, {"xlsx_tpl": second.id})
    assert response.status_code == 200
    sheet = load_workbook(BytesIO(response.content)).worksheets[0]
    assert sheet["A1"].value == "XLSX-B"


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


def test_doc_template_page_and_upload(editor_client, db, media_root):
    page = editor_client.get("/templates/", {"doc": "doc"})
    assert page.status_code == 200
    assert page.context["is_doc"] is True
    assert page.context["active_path"] == "file"
    assert page.context["active_fmt"] == "docx"

    uploaded = editor_client.post(
        "/templates/?doc=doc&path=file&fmt=docx",
        {
            "action": "file_upload",
            "kind": "doc",
            "fmt": "docx",
            "name": "稿件模板",
            "file": SimpleUploadedFile(
                "doc.docx", build_builtin_docx("doc"), content_type=DOCX_CONTENT_TYPE),
        },
    )
    assert uploaded.status_code == 302
    assert OutputTpl.objects.filter(kind="doc", fmt="docx").exists()


def test_doc_batch_download_uses_doc_template_without_forced_header(editor_client, db, media_root):
    reporter = OAUser.objects.create(username="__tpl_doc__")
    doc = Doc.objects.create(
        DocTitle="稿件模板测试", DocContent="<p>第一段正文</p><p>第二段正文</p>",
        Reporter=reporter.id, type=0, status=1, gjdata=datetime(2026, 11, 9),
        DocData=datetime(2026, 11, 8),
    )
    save_output_template("doc", "docx", "稿件模板", build_builtin_docx("doc"), "doc.docx")

    response = editor_client.get("/docs/batch/download/", {"ids": str(doc.id)})
    assert response.status_code == 200
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        data = archive.read(archive.namelist()[0])

    text = _docx_text(data)
    assert "稿件模板测试" in text
    assert "第一段正文" in text
    assert "第二段正文" in text
    assert "2026-11-09" in text
    # 模板里没有的旧 ASP 稿头不应被系统补上。
    assert "审核：" not in text


def test_doc_batch_download_without_template_has_no_forced_header(editor_client, db, media_root):
    reporter = OAUser.objects.create(username="__tpl_doc2__")
    doc = Doc.objects.create(
        DocTitle="无模板稿件", DocContent="<p>只有正文</p>",
        Reporter=reporter.id, type=0, status=1, DocData=datetime(2026, 11, 8),
    )
    response = editor_client.get("/docs/batch/download/", {"ids": str(doc.id)})
    assert response.status_code == 200
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        data = archive.read(archive.namelist()[0])
    text = _docx_text(data)
    assert "无模板稿件" in text
    assert "只有正文" in text
    assert "类型：" not in text
    assert "审核：" not in text


def test_rundown_docx_bytes_without_template_returns_none(db, media_root):
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), create_time=datetime(2026, 11, 7, 8, 0))
    assert rundown_docx_bytes(rundown) is None


def test_docform_xlsx_list_template_keeps_reserved_rows_blank(editor_client, db, media_root):
    """列表式模板预留 8 行、3 篇时：一篇一行，剩余预留行清空，不复制整表。"""
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "{sitename} 审播单"
    tokens = ["{i_seq}", "{i_title}", "{i_reporter}", "{i_gjdate}"]
    for row in range(2, 10):
        for col, token in enumerate(tokens, start=1):
            sheet.cell(row=row, column=col, value=token)
    path = template_path("docform", "xlsx")
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)

    reporter = OAUser.objects.create(username="__list_xlsx__")
    docs = [
        Doc.objects.create(
            DocTitle=title, DocContent="<p>x</p>", Reporter=reporter.id,
            type=0, status=1, DocData=datetime(2026, 11, 5),
        )
        for title in ("列表一", "列表二", "列表三")
    ]
    response = editor_client.get(
        "/docform/xlsx/", {"ids": ",".join(str(doc.id) for doc in docs)})
    assert response.status_code == 200
    result = load_workbook(BytesIO(response.content))
    assert len(result.worksheets) == 1, "列表式模板不应按篇复制整张工作表"

    ws = result.worksheets[0]
    titles = [(ws.cell(row=row, column=2).value or "") for row in range(2, 10)]
    assert titles == ["列表一", "列表二", "列表三", "", "", "", "", ""]
    seqs = [(ws.cell(row=row, column=1).value or "") for row in range(2, 10)]
    assert seqs == ["1", "2", "3", "4", "5", "6", "7", "8"], "空行应继续编号"
    leftovers = [
        cell.value for row in ws.iter_rows() for cell in row
        if isinstance(cell.value, str) and "{i_" in cell.value
    ]
    assert leftovers == [], "剩余预留行仍残留条目令牌"


def test_docform_xlsx_trim_removes_unused_reserved_rows(editor_client, db, media_root):
    """trim 策略：预留 8 行、3 篇时只保留表头 + 3 行，不留空行。"""
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "{sitename} 审播单"
    tokens = ["{i_seq}", "{i_title}", "{i_reporter}", "{i_gjdate}"]
    for row in range(2, 10):
        for col, token in enumerate(tokens, start=1):
            sheet.cell(row=row, column=col, value=token)
    buffer = BytesIO()
    workbook.save(buffer)
    tpl = save_output_template(
        "docform", "xlsx", "trim", buffer.getvalue(), "trim.xlsx",
        reserve_policy="trim")

    reporter = OAUser.objects.create(username="__trim_xlsx__")
    docs = [
        Doc.objects.create(
            DocTitle=title, DocContent="<p>x</p>", Reporter=reporter.id,
            type=0, status=1, DocData=datetime(2026, 11, 5),
        )
        for title in ("列表一", "列表二", "列表三")
    ]
    response = editor_client.get(
        "/docform/xlsx/", {"ids": ",".join(str(doc.id) for doc in docs),
                           "xlsx_tpl": str(tpl.id)})
    assert response.status_code == 200
    ws = load_workbook(BytesIO(response.content)).worksheets[0]
    assert ws.max_row == 4, "trim 应删除未用预留行"
    assert [ws.cell(row=row, column=2).value for row in range(2, 5)] == [
        "列表一", "列表二", "列表三"]
    assert ws.cell(row=5, column=2).value is None


def test_rundown_xlsx_trim_removes_unused_reserved_rows(editor_client, db, media_root):
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "{sitename} 播出串联单"
    tokens = ["{i_seq}", "{i_colname}", "{i_title}", "{i_reporter}",
              "{i_duration}", "{i_source}", "{i_remark}"]
    for row in range(2, 10):
        for col, token in enumerate(tokens, start=1):
            sheet.cell(row=row, column=col, value=token)
    buffer = BytesIO()
    workbook.save(buffer)
    save_output_template(
        "rundown", "xlsx", "trim", buffer.getvalue(), "trim.xlsx",
        reserve_policy="trim")

    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="今日要闻", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    for index, title in enumerate(("串联一", "串联二", "串联三"), start=1):
        RundownItem.objects.create(
            rundown_id=rundown.id, sortno=index, title=title,
            reporter="李四", duration="1:20", source="本台",
        )

    response = editor_client.get("/rundown/%d/xlsx/" % rundown.id)
    assert response.status_code == 200
    ws = load_workbook(BytesIO(response.content)).worksheets[0]
    assert ws.max_row == 4, "trim 应删除未用预留行"
    assert [ws.cell(row=row, column=3).value for row in range(2, 5)] == [
        "串联一", "串联二", "串联三"]
    assert ws.cell(row=5, column=3).value is None


def test_rundown_batch_export_uses_selected_docx_template(editor_client, db, media_root):
    """串联单批量打包导出可按批次选择 Word 文件模板。"""
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="批量导出", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="条目", reporter="李四",
        duration="1:20", source="本台",
    )

    def make_docx(marker: str) -> bytes:
        document = Document()
        document.add_paragraph(marker)
        document.add_paragraph("{title}")
        buffer = BytesIO()
        document.save(buffer)
        return buffer.getvalue()

    save_output_template("rundown", "docx", "A版", make_docx("模板A"), "a.docx")
    b = save_output_template("rundown", "docx", "B版", make_docx("模板B"), "b.docx")

    response = editor_client.get(
        "/rundown/export/",
        {"shape": "zip", "fmt": "doc", "ids": str(rundown.id),
         "docx_tpl": str(b.id)})
    assert response.status_code == 200
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        name = archive.namelist()[0]
        data = archive.read(name)
    assert "模板B" in _docx_text(data), "批量导出未使用所选 Word 模板"


def test_docform_export_selects_specific_file_template(editor_client, db, media_root):
    """打印页可为本批次选择 Word / Excel 模板，未选择时回退默认模板。"""
    reporter = OAUser.objects.create(username="__tpl_choose__")
    doc = Doc.objects.create(
        DocTitle="选模板稿件", DocContent="<p>x</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )

    def make_docx(marker: str) -> bytes:
        document = Document()
        document.add_paragraph(marker)
        document.add_table(rows=1, cols=1).cell(0, 0).text = "{i_title_full}"
        buffer = BytesIO()
        document.save(buffer)
        return buffer.getvalue()

    a = save_output_template("docform", "docx", "A版", make_docx("模板A"), "a.docx")
    b = save_output_template("docform", "docx", "B版", make_docx("模板B"), "b.docx")
    assert a.is_default and not b.is_default

    default = editor_client.get("/docform/docx/", {"ids": str(doc.id)}).content
    assert "模板A" in _docx_text(default)
    chosen = editor_client.get(
        "/docform/docx/", {"ids": str(doc.id), "docx_tpl": str(b.id)}).content
    assert "模板B" in _docx_text(chosen)
    assert "模板A" not in _docx_text(chosen)

    def make_xlsx(marker: str) -> bytes:
        workbook = Workbook()
        sheet = workbook.active
        sheet["A1"] = marker
        sheet["A2"] = "{i_title}"
        buffer = BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    save_output_template("docform", "xlsx", "XLSX-A", make_xlsx("XLSX-A"), "a.xlsx")
    xb = save_output_template("docform", "xlsx", "XLSX-B", make_xlsx("XLSX-B"), "b.xlsx")
    response = editor_client.get(
        "/docform/xlsx/", {"ids": str(doc.id), "xlsx_tpl": str(xb.id)})
    assert response.status_code == 200
    sheet = load_workbook(BytesIO(response.content)).worksheets[0]
    assert sheet["A1"].value == "XLSX-B"

    page = editor_client.get("/docform/print/", {"ids": str(doc.id)}).content.decode("utf-8")
    assert "B版" in page and "XLSX-B" in page


def test_rundown_xlsx_list_template_keeps_reserved_rows_blank(editor_client, db, media_root):
    """串联单列表式模板预留 8 行、3 篇时：一篇一行，不再整段复制同一篇。"""
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "{sitename} 播出串联单"
    tokens = ["{i_seq}", "{i_colname}", "{i_title}", "{i_reporter}",
              "{i_duration}", "{i_source}", "{i_remark}"]
    for row in range(2, 10):
        for col, token in enumerate(tokens, start=1):
            sheet.cell(row=row, column=col, value=token)
    path = template_path("rundown", "xlsx")
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)

    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="今日要闻", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    for index, title in enumerate(("串联一", "串联二", "串联三"), start=1):
        RundownItem.objects.create(
            rundown_id=rundown.id, sortno=index, title=title,
            reporter="李四", duration="1:20", source="本台",
        )

    response = editor_client.get("/rundown/%d/xlsx/" % rundown.id)
    assert response.status_code == 200
    result = load_workbook(BytesIO(response.content))
    assert len(result.worksheets) == 1
    ws = result.worksheets[0]
    titles = [(ws.cell(row=row, column=3).value or "") for row in range(2, 10)]
    assert titles == ["串联一", "串联二", "串联三", "", "", "", "", ""]
    seqs = [(ws.cell(row=row, column=1).value or "") for row in range(2, 10)]
    assert seqs == ["1", "2", "3", "4", "5", "6", "7", "8"], "空行应继续编号"
    leftovers = [
        cell.value for row in ws.iter_rows() for cell in row
        if isinstance(cell.value, str) and "{i_" in cell.value
    ]
    assert leftovers == [], "剩余预留行仍残留条目令牌"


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


def test_picker_opens_batch_meta_for_selected_docs(editor_client, db):
    """打印页「去校对」带入的 ids 会预勾选并自动打开批量改元数据。"""
    reporter = OAUser.objects.create(username="__meta_picker__")
    docs = [
        Doc.objects.create(
            DocTitle=title, DocContent="<p>x</p>", Reporter=reporter.id,
            type=0, status=1, DocData=datetime(2026, 11, 5),
        )
        for title in ("带入一", "带入二")
    ]
    page = editor_client.get("/docform/", {
        "ids": "%d,%d" % (docs[0].id, docs[1].id), "meta": "1"})
    assert page.status_code == 200
    assert page.context["selected_ids"] == [docs[0].id, docs[1].id]
    assert page.context["meta_open"] is True
    html = page.content.decode("utf-8")
    assert 'id="dfMetaDialog"' in html
    assert 'value="%d" checked' % docs[0].id in html


def test_docform_meta_batch_keeps_collaborators_when_only_main_changes(editor_client, db):
    """只改主记者时不清空合作记者；显式传 rc 时才同步合作记者。"""
    main = OAUser.objects.create(username="__meta_main__")
    new_main = OAUser.objects.create(username="__meta_new__")
    coop = OAUser.objects.create(username="__meta_coop__")
    other = OAUser.objects.create(username="__meta_other__")
    doc = Doc.objects.create(
        DocTitle="批量元数据", DocContent="<p>x</p>", Reporter=main.id,
        type=0, status=0, DocData=datetime(2026, 11, 5),
    )
    DocReporter.objects.create(doc_id=doc.id, user_id=main.id)
    DocReporter.objects.create(doc_id=doc.id, user_id=coop.id)

    response = editor_client.post("/docform/meta/", {
        "n": "1", "i0": str(doc.id), "rm0": str(new_main.id),
        "s0": "2", "y0": "1", "g0": "2026-11-06",
    })
    assert response.status_code == 200
    assert response.json()["ok"] is True
    doc.refresh_from_db()
    assert doc.Reporter == new_main.id
    assert doc.status == 2
    assert doc.type == 1
    assert doc.gjdata.date().isoformat() == "2026-11-06"
    assert DocReporter.objects.filter(doc_id=doc.id, user_id=coop.id).exists(), (
        "只改主记者不应清掉合作记者")

    response = editor_client.post("/docform/meta/", {
        "n": "1", "i0": str(doc.id), "rm0": "0", "rc0": str(other.id)})
    assert response.json()["ok"] is True
    assert DocReporter.objects.filter(doc_id=doc.id, user_id=other.id).exists()
    assert not DocReporter.objects.filter(doc_id=doc.id, user_id=coop.id).exists()


def test_print_pages_are_read_only(editor_client, db, media_root):
    """输出页不再承担编辑；串联单去编排、审播单去校对。"""
    reporter = OAUser.objects.create(username="__readonly__")
    doc = Doc.objects.create(
        DocTitle="只读打印", DocContent="<p>x</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="只读串联", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="条目", reporter="李四",
        duration="1:20", source="本台",
    )

    docform = editor_client.get(
        "/docform/print/", {"ids": str(doc.id), "out": "web"})
    df_html = docform.content.decode("utf-8")
    assert 'id="rdxEditBtn"' not in df_html
    assert 'id="rdxSaveBtn"' not in df_html
    assert "docform_edit.js" not in df_html
    assert "去校对" in df_html
    assert "meta=1" in docform.context["edit_url"]

    rundown_page = editor_client.get(
        "/rundown/%d/print/" % rundown.id, {"out": "web"})
    rd_html = rundown_page.content.decode("utf-8")
    assert 'id="rdEditBtn"' not in rd_html
    assert "rundown_print.js" not in rd_html
    assert "去编排" in rd_html

    gone = editor_client.post(
        "/rundown/%d/items/quick-edit/" % rundown.id, {"n": "1"})
    assert gone.status_code == 404


def test_doc_print_uses_template_and_posted_content(
        editor_client, db, media_root, monkeypatch):
    """单篇打印走稿件 Word 模板，并用编辑器提交的当前标题/正文。"""
    reporter = OAUser.objects.create(username="__doc_print__")
    doc = Doc.objects.create(
        DocTitle="旧标题", DocContent="<p>旧正文</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )
    document = Document()
    document.add_paragraph("打印模板标记")
    document.add_paragraph("{doc_title}")
    document.add_paragraph("{body}")
    buffer = BytesIO()
    document.save(buffer)
    save_output_template("doc", "docx", "打印模板", buffer.getvalue(), "print.docx")

    captured: list[bytes] = []
    monkeypatch.setattr("core.docs_export.office_pdf.available", lambda: True)
    monkeypatch.setattr(
        "core.docs_export.office_pdf.convert_to_pdf",
        lambda data, ext: captured.append(data) or b"%PDF-1.4",
    )
    response = editor_client.post("/docs/print/", {
        "doc_id": str(doc.id),
        "DocTitle": "打印新标题",
        "EditorContent": "<p>打印新正文</p>",
        "raw": "1",
    })
    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/pdf")
    text = _docx_text(captured[0])
    assert "打印模板标记" in text
    assert "打印新标题" in text
    assert "打印新正文" in text
    assert "旧标题" not in text


def test_doc_print_new_doc_falls_back_to_html(editor_client, db, monkeypatch):
    """未保存的新稿也能打印；默认走网页稿纸，立即弹出打印。"""
    monkeypatch.setattr("core.docs_export.office_pdf.available", lambda: False)
    response = editor_client.post("/docs/print/", {
        "doc_id": "0",
        "DocTitle": "新稿标题",
        "EditorContent": "<p>新稿正文</p>",
        "doc_type": "1",
        "reporter": "临时记者",
        "tags": "时政",
    })
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "新稿标题" in html
    assert "新稿正文" in html
    assert "新媒体稿件" in html
    assert "未审" in html
    assert "未安装 PDF" not in html


def test_doc_print_get_saved_doc_html_fallback(
        editor_client, db, media_root, monkeypatch):
    reporter = OAUser.objects.create(username="__doc_print_get__")
    doc = Doc.objects.create(
        DocTitle="已保存标题", DocContent="<p>已保存正文</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )
    monkeypatch.setattr("core.docs_export.office_pdf.available", lambda: False)
    response = editor_client.get("/docs/%d/print/" % doc.id)
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "已保存标题" in html
    assert "已保存正文" in html
    assert "未找到自定义稿件模板" in html


def test_doc_print_returns_pdfjs_stage(editor_client, db, monkeypatch):
    """默认打印返回 PDF.js 承载页，页面内嵌 PDF 并自动调起打印。"""
    reporter = OAUser.objects.create(username="__doc_stage__")
    doc = Doc.objects.create(
        DocTitle="承载页稿件", DocContent="<p>x</p>", Reporter=reporter.id,
        type=0, status=1, DocData=datetime(2026, 11, 5),
    )
    monkeypatch.setattr("core.docs_export.office_pdf.available", lambda: True)
    monkeypatch.setattr(
        "core.docs_export.office_pdf.convert_to_pdf",
        lambda data, ext: b"%PDF-1.4",
    )
    response = editor_client.post("/docs/print/", {
        "doc_id": str(doc.id),
        "DocTitle": "承载页稿件",
        "EditorContent": "<p>x</p>",
    })
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "pdf.min.mjs" in html
    assert "vendor/pdfjs/cmaps/" in html
    payload = html.split('type="application/pdf-base64">', 1)[1]
    payload = payload.split("</script>", 1)[0].strip()
    assert base64.b64decode(payload) == b"%PDF-1.4"


def test_doc_editor_keeps_single_print_action(editor_client, db):
    """编辑页只保留一个「打印」，不再并列「模板 PDF」。"""
    page = editor_client.get("/docs/new/")
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert 'id="docPrintForm"' in html
    assert "模板 PDF" not in html
