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

from core import office_pdf, rbac
from core.auth import populate_session
from core.output.docx import build_builtin_docx
from core.http_utils import (
    DOCX_CONTENT_TYPE,
    ODS_CONTENT_TYPE,
    ODT_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
)
from core.models import Doc, DocReporter, OAUser, OutputTpl, Rundown, RundownItem
from core.print_corrections import decode as decode_corrections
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
    populate_session(store, OAUser.objects.get(pk=uid))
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


def _stage_payload(html: str) -> str:
    """取 PDF.js 承载页里内嵌的 base64；承载页可能带 data-url 属性。"""
    tail = html.split('type="application/pdf-base64"', 1)[1]
    return tail.split(">", 1)[1].split("</script>", 1)[0].strip()


def test_file_template_page_switches_format(editor_client):
    for fmt, label, hint in (
            ("docx", "文字文档", "DOCX / ODT"),
            ("xlsx", "表格文档", "XLSX / ODS")):
        response = editor_client.get("/templates/type/rundown/?fmt=%s&tab=files" % fmt)
        assert response.status_code == 200
        html = response.content.decode("utf-8")
        assert "模板文件" in html
        assert label in html
        assert hint in html, "上传说明未标注可接受的开放文档格式"
        assert "模板工具" in html, "模板文件缺少模板工具菜单"
        assert 'id="tplUploadModal"' in html, "上传模板应改为对话框"
        assert 'data-bs-target="#tplUploadModal"' in html, "上传按钮应打开对话框"
        assert "上传新模板</h2>" not in html, "旧的独立上传大卡片应已移除"
        assert "Word (.docx)" not in html and "Excel (.xlsx)" not in html, "格式描述仍依赖厂商名称"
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


@pdf_test
def test_upload_odt_converts_to_internal_docx(editor_client, media_root):
    """ODT 模板上传时转存为 DOCX，后续令牌识别与填充不变。"""
    odt = office_pdf.convert_format(build_builtin_docx("rundown"), ".docx", "odt")
    upload = SimpleUploadedFile("rundown.odt", odt, content_type=ODT_CONTENT_TYPE)
    response = editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_upload", "kind": "rundown", "fmt": "docx", "file": upload},
    )
    assert response.status_code == 302
    assert "msg=fileok" in response["Location"]
    tpl = OutputTpl.objects.get(kind="rundown", fmt="docx")
    assert tpl.file.name.endswith(".docx"), "ODT 应转存为内部 DOCX"
    assert tpl.source_file.name.endswith(".odt"), "原始 ODT 应留存"
    page = editor_client.get("/templates/type/rundown/?fmt=docx&tab=files")
    html = page.content.decode("utf-8")
    assert "模板体检" in html
    assert "原始 ODT" in html, "模板列表应标注原始格式"

    original = editor_client.get(
        "/templates/?doc=rundown&path=file&fmt=docx&download=current-docx-rundown")
    assert original.status_code == 200
    assert original["Content-Type"] == ODT_CONTENT_TYPE, "默认下载应返回原始 ODT"
    working = editor_client.get(
        "/templates/?doc=rundown&path=file&fmt=docx"
        "&download=current-docx-rundown&out=docx")
    assert working.status_code == 200
    assert working["Content-Type"] == DOCX_CONTENT_TYPE, "out=docx 应返回工作副本"


@pdf_test
def test_download_current_as_odf(editor_client, media_root):
    """当前模板可按 out=odt/ods 下载为开放文档。"""
    upload = SimpleUploadedFile(
        "rundown.docx", build_builtin_docx("rundown"), content_type=DOCX_CONTENT_TYPE)
    editor_client.post(
        "/templates/?doc=rundown&path=file&fmt=docx",
        {"action": "file_upload", "kind": "rundown", "fmt": "docx", "file": upload},
    )
    response = editor_client.get(
        "/templates/?doc=rundown&path=file&fmt=docx&download=current-docx-rundown&out=odt")
    assert response.status_code == 200
    assert response["Content-Type"] == ODT_CONTENT_TYPE
    assert response.content[:2] == b"PK", "ODT 应为 ZIP 容器"
    assert "filename*=UTF-8" in response["Content-Disposition"]

    ods = editor_client.get(
        "/templates/?doc=docform&path=file&fmt=xlsx&download=builtin-xlsx-docform&out=ods")
    assert ods.status_code == 200
    assert ods["Content-Type"] == ODS_CONTENT_TYPE
    assert ods.content[:2] == b"PK"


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


def test_workbench_only_keeps_file_templates(editor_client, media_root):
    """旧网页自制表入口已拆除，工作台只保留文件模板。"""
    response = editor_client.get("/templates/?doc=rundown")
    assert response.context["active_path"] == "file"

    assert editor_client.get("/templates/?doc=rundown&path=table").status_code == 200
    assert editor_client.get("/templates/legacy/").status_code == 404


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
        title="默认模板稿件", content="<p>x</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
    )
    response = editor_client.get("/docform/docx/", {"ids": str(doc.id)})
    assert response.status_code == 200
    text = _docx_text(response.content)
    assert "自定义模板标记" in text, "导出未使用默认的 OutputTpl"
    assert "默认模板稿件" in text


@pdf_test
def test_print_entries_redirect_to_pdf_stage(editor_client, db, media_root):
    """打印入口直接进入 PDF.js 承载页，不再经过中间预览页。"""
    reporter = OAUser.objects.create(username="__tpl_print__")
    doc = Doc.objects.create(
        title="打印入口稿件", content="<p>x</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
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
    assert docform.status_code == 302
    assert docform["Location"].startswith("/docform/pdf/")
    rundown_page = editor_client.get("/rundown/%d/print/" % rundown.id)
    assert rundown_page.status_code == 302
    assert rundown_page["Location"] == "/rundown/%d/pdf/" % rundown.id


def test_docform_print_redirect_keeps_ids_and_template(editor_client, db):
    """重定向到 PDF 时保留选稿与显式模板参数。"""
    reporter = OAUser.objects.create(username="__df_back__")
    doc = Doc.objects.create(
        title="返回筛选稿件", content="<p>x</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
    )
    response = editor_client.get("/docform/print/", {
        "ids": str(doc.id), "docx_tpl": "7"})
    assert response.status_code == 302
    query = parse_qs(urlparse(response["Location"]).query)
    assert query["ids"] == [str(doc.id)]
    assert query["docx_tpl"] == ["7"]


def test_docform_print_corrections_are_ephemeral(editor_client, db):
    """校订表只覆盖本次打印：POST 编进 ov 并透传到承载页，稿件库不变。"""
    reporter = OAUser.objects.create(username="__proof_reporter__")
    doc = Doc.objects.create(
        title="校订前标题", content="<p>x</p>", reporter_id=reporter.id,
        platform_id="standard", status=0, submitted_at=datetime(2026, 11, 5),
    )
    data = editor_client.get("/docform/proof/", {"ids": str(doc.id)}).json()
    assert data["ok"] is True
    row = data["rows"][0]
    assert "校订前标题" in row["title"]
    assert row["reporter"] == "__proof_reporter__"
    assert row["status"] == "0"

    response = editor_client.post("/docform/pdf/", {
        "ids": str(doc.id),
        f"f_{doc.id}_title": "校订后标题",
        f"f_{doc.id}_status": "1",
    })
    assert response.status_code == 302
    location = response["Location"]
    token = parse_qs(urlparse(location).query)["ov"][0]
    payload = decode_corrections(token)
    assert payload["d"][str(doc.id)] == {"title": "校订后标题", "status": "1"}

    stage = editor_client.get(location)
    assert stage.status_code == 200
    assert token in stage.content.decode("utf-8")

    # 没有改动时不带 ov；坏的 ov 明确报错，避免「以为改了、其实按原样打印」
    plain = editor_client.post("/docform/pdf/", {"ids": str(doc.id)})
    assert plain.status_code == 302
    assert "ov=" not in plain["Location"]
    bad = editor_client.get("/docform/pdf/", {"ids": str(doc.id), "ov": "bad"})
    assert bad.status_code == 400

    doc.refresh_from_db()
    assert doc.title == "校订前标题"
    assert doc.status == 0


def test_rundown_print_takes_page_edits_without_saving(editor_client, db, media_root):
    """编排页「打印 PDF」带上未保存修改，但只用于本次输出。"""
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="原标题", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    item = RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="原条目", reporter="李四",
        duration="1:20", source="本台", remark="",
    )
    response = editor_client.post("/rundown/%d/pdf/" % rundown.id, {
        "md_title": "改后标题",
        "md_colname": "改后栏目",
        f"rn_{item.id}_col": "改后条目栏目",
        f"rn_{item.id}_title": "改后条目",
        f"rn_{item.id}_rep": "王五",
        f"rn_{item.id}_dur": "2分",
        f"rn_{item.id}_src": "新媒体",
        f"rn_{item.id}_rem": "改后备注",
    })
    assert response.status_code == 302
    token = parse_qs(urlparse(response["Location"]).query)["ov"][0]
    payload = decode_corrections(token)
    assert payload["h"] == {"title": "改后标题", "colname": "改后栏目"}
    assert payload["i"][str(item.id)] == {
        "colname": "改后条目栏目", "title": "改后条目", "reporter": "王五",
        "duration": "2:00", "source": "新媒体", "remark": "改后备注",
    }

    text = _docx_text(rundown_docx_bytes(
        rundown, use_builtin=True,
        overrides={"h": payload["h"], "i": payload["i"]}))
    assert "改后标题" in text
    assert "改后条目" in text
    assert "2:00" in text
    # 打印校订改了时长后，抬头合计也按校订值重算
    assert "2 分 0 秒" in text

    rundown.refresh_from_db()
    item.refresh_from_db()
    assert rundown.title == "原标题"
    assert item.title == "原条目"


def test_rundown_edit_exposes_print_and_export_actions(editor_client, db, media_root):
    """编排页直接给打印与导出入口，不再经打印中间页。"""
    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="输出方式", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    html = editor_client.get("/rundown/%d/edit/" % rundown.id).content.decode("utf-8")
    assert "打印 PDF" in html
    assert "/rundown/%d/pdf/" % rundown.id in html
    assert "下载文字文档（DOCX）" in html
    assert "下载表格（XLSX）" in html
    assert "下载纯文本" not in html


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
        title="稿件模板测试", content="<p>第一段正文</p><p>第二段正文</p>",
        reporter_id=reporter.id, platform_id="standard", status=1, play_at=datetime(2026, 11, 9),
        submitted_at=datetime(2026, 11, 8),
    )
    save_output_template("doc", "docx", "稿件模板", build_builtin_docx("doc"), "doc.docx")

    response = editor_client.get("/docs/batch/download/", {"ids": str(doc.id)})
    assert response.status_code == 200
    payload = (
        b"".join(response.streaming_content)
        if getattr(response, "streaming", False) else response.content
    )
    with zipfile.ZipFile(BytesIO(payload)) as archive:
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
        title="无模板稿件", content="<p>只有正文</p>",
        reporter_id=reporter.id, platform_id="standard", status=1, submitted_at=datetime(2026, 11, 8),
    )
    response = editor_client.get("/docs/batch/download/", {"ids": str(doc.id)})
    assert response.status_code == 200
    payload = (
        b"".join(response.streaming_content)
        if getattr(response, "streaming", False) else response.content
    )
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        data = archive.read(archive.namelist()[0])
    text = _docx_text(data)
    assert "无模板稿件" in text
    assert "只有正文" in text
    assert "类型：" not in text
    assert "审核：" not in text


def test_doc_batch_download_rejects_oversized_total(editor_client, db, media_root):
    from django.test import override_settings

    reporter = OAUser.objects.create(username="__tpl_doc_limit__")
    doc = Doc.objects.create(
        title="超限稿件", content="<p>正文</p>",
        reporter_id=reporter.id, platform_id="standard", status=1,
        submitted_at=datetime(2026, 11, 8),
    )
    with override_settings(DOC_EXPORT_BATCH_MAX_BYTES=100):
        response = editor_client.get("/docs/batch/download/", {"ids": str(doc.id)})
    assert response.status_code == 413
    assert "导出内容过大" in response.content.decode("utf-8")


@pdf_test
def test_doc_batch_merge_into_one(editor_client, db, media_root):
    """多篇稿件可按模板合并为一篇，并支持 PDF 承载页直接打印。"""
    reporter = OAUser.objects.create(username="__tpl_merge_doc__")
    first = Doc.objects.create(
        title="合并稿一", content="<p>第一篇正文</p>",
        reporter_id=reporter.id, platform_id="standard", status=1, submitted_at=datetime(2026, 11, 8),
    )
    second = Doc.objects.create(
        title="合并稿二", content="<p>第二篇正文</p>",
        reporter_id=reporter.id, platform_id="standard", status=1, submitted_at=datetime(2026, 11, 8),
    )
    ids = "%d,%d" % (first.id, second.id)

    response = editor_client.get(
        "/docs/batch/download/", {"ids": ids, "merge": "1"})
    assert response.status_code == 200
    assert response["Content-Type"] == DOCX_CONTENT_TYPE, "合并下载不应返回 ZIP"
    text = _docx_text(response.content)
    assert "合并稿一" in text and "第一篇正文" in text
    assert "合并稿二" in text and "第二篇正文" in text

    stage = editor_client.get(
        "/docs/batch/download/", {"ids": ids, "merge": "1", "fmt": "pdf"})
    assert stage.status_code == 200
    html = stage.content.decode("utf-8")
    assert 'data-url="/docs/batch/download/' in html, "PDF 承载页应延迟取 PDF"
    assert 'type="application/pdf-base64" data-url' in html

    raw = editor_client.get(
        "/docs/batch/download/", {"ids": ids, "merge": "1", "fmt": "pdf", "raw": "1"})
    assert raw.status_code == 200
    assert raw.content[:4] == b"%PDF"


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
            title=title, content="<p>x</p>", reporter_id=reporter.id,
            platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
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
            title=title, content="<p>x</p>", reporter_id=reporter.id,
            platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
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
        "/rundown/export/", {"ids": str(rundown.id), "docx_tpl": str(b.id)})
    assert response.status_code == 200
    assert "模板B" in _docx_text(response.content), "导出未使用所选 Word 模板"


def test_docform_export_selects_specific_file_template(editor_client, db, media_root):
    """打印页可为本批次选择 Word / Excel 模板，未选择时回退默认模板。"""
    reporter = OAUser.objects.create(username="__tpl_choose__")
    doc = Doc.objects.create(
        title="选模板稿件", content="<p>x</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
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

    page = editor_client.get("/rundown/%d/pdf/" % rundown.id)
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "pdf.min.mjs?v=" in html, "PDF.js 模块应带版本参数，避免缓存错误 MIME"
    assert 'data-url="/rundown/%d/pdf/' % rundown.id in html, "承载页应延迟取 PDF"
    assert "raw=1" in html

    response = editor_client.get("/rundown/%d/pdf/" % rundown.id, {"raw": "1"})
    assert response.status_code == 200
    assert response["Content-Type"] == PDF_CONTENT_TYPE
    assert "inline" in response["Content-Disposition"]
    assert response.content.startswith(b"%PDF")


def test_docform_docx_endpoint(editor_client, db, media_root):
    reporter = OAUser.objects.create(username="__docform_reporter__")
    doc = Doc.objects.create(
        title="县城新区正式通车", content="<p>今天正式通车。</p>",
        reporter_id=reporter.id, platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
    )

    response = editor_client.get("/docform/docx/", {"ids": str(doc.id)})
    assert response.status_code == 200
    assert response["Content-Type"] == DOCX_CONTENT_TYPE
    text = _docx_text(response.content)
    assert "县城新区正式通车" in text
    assert "__docform_reporter__" in text


def test_docform_pdf_post_overrides_are_whitelisted(editor_client, db, media_root):
    reporter = OAUser.objects.create(username="__docform_ov__")
    doc = Doc.objects.create(
        title="原标题", content="<p>x</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
    )
    response = editor_client.post(
        "/docform/pdf/",
        {
            "ids": str(doc.id),
            "f_%d_title" % doc.id: " 校订标题 ",
            "f_%d_bogus" % doc.id: "x",
        },
    )
    assert response.status_code == 302
    query = parse_qs(urlparse(response["Location"]).query)
    assert query["ids"] == [str(doc.id)]
    payload = decode_corrections(query["ov"][0])
    assert payload["d"][str(doc.id)] == {"title": "校订标题"}


@pdf_test
def test_docform_pdf_endpoint(editor_client, db, media_root):
    reporter = OAUser.objects.create(username="__pdf_reporter__")
    doc = Doc.objects.create(
        title="县城新区正式通车", content="<p>今天正式通车。</p>",
        reporter_id=reporter.id, platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
    )

    page = editor_client.get("/docform/pdf/", {"ids": str(doc.id)})
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "pdf.min.mjs" in html
    assert 'data-url="/docform/pdf/' in html, "承载页应延迟取 PDF"
    assert "raw=1" in html

    response = editor_client.get("/docform/pdf/", {"ids": str(doc.id), "raw": "1"})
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
            title=title, content="<p>x</p>", reporter_id=reporter.id,
            platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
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
        title="头条一", content="<p>一</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
    )
    second = Doc.objects.create(
        title="头条二", content="<p>二</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 6),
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
            title=title, content="<p>x</p>", reporter_id=reporter.id,
            platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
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


def test_docform_page_is_merged_into_docs_batch_bar(editor_client, db):
    """审播单不再单设页面；打印与导出动作回到稿件库多选栏。"""
    assert editor_client.get("/docform/").status_code == 404
    html = editor_client.get("/docs/").content.decode("utf-8")
    assert "打印审播单" in html
    assert 'data-docform-url="/docform/print/"' in html
    assert 'data-docform-docx-url="/docform/docx/"' in html
    assert 'data-docform-xlsx-url="/docform/xlsx/"' in html
    # 合并导出的是文件而不是稿件记录：文案必须写明「一份文件」，避免误解为合并单据
    assert "合并为一份文件" in html
    assert "不会合并稿件记录" in html
    assert 'id="boMergeDocx"' in html and 'id="boMergePdf"' in html
    assert "批量改元数据" not in html
    assert "把稿件加入节目单" in html, "加入节目单弹窗标题应明确是选择目标单"
    assert 'id="rdAppendList"' in html and 'id="rdAppendRd"' not in html
    assert "batchops.js?v=" in html
    assert "batchops.js?v=20261102" not in html, "脚本版本未随实现更新"

    gone = editor_client.post(
        "/rundown/0/items/quick-edit/", {"n": "1"})
    assert gone.status_code == 404


def test_doc_print_uses_template_and_posted_content(
        editor_client, db, media_root, monkeypatch):
    """单篇打印走稿件 Word 模板，并用编辑器提交的当前标题/正文。"""
    reporter = OAUser.objects.create(username="__doc_print__")
    doc = Doc.objects.create(
        title="旧标题", content="<p>旧正文</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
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
        "doc_type": "newmedia",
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
        title="已保存标题", content="<p>已保存正文</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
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
        title="承载页稿件", content="<p>x</p>", reporter_id=reporter.id,
        platform_id="standard", status=1, submitted_at=datetime(2026, 11, 5),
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
    assert base64.b64decode(_stage_payload(html)) == b"%PDF-1.4"


def test_doc_editor_keeps_single_print_action(editor_client, db):
    """编辑页只保留一个「打印」，不再并列「模板 PDF」。"""
    page = editor_client.get("/docs/new/")
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert 'id="docPrintForm"' in html
    assert "模板 PDF" not in html
