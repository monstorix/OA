"""输出方案（原表单类型）与按数据源解析的集成测试（独立 PG 测试库）。

    pytest -m integration tests/test_formtypes_integration.py
"""

from __future__ import annotations

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from docx import Document
from io import BytesIO
from pathlib import Path

from core import rbac, rd_templates
from core.auth import populate_session
from core.formtypes import source_kinds, source_of, type_by_code
from core.http_utils import DOCX_CONTENT_TYPE
from core.models import FormType, OAUser, OutputTpl, Rundown, RundownCol
from core.output.docx import build_builtin_docx
from core.output.templates import (
    delete_output_template,
    output_templates_for,
    resolve_template_info_for,
    save_output_template,
    template_path,
)

pytestmark = pytest.mark.integration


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
    user = OAUser.objects.create(username="__ft_editor__")
    return _session_client(user.id, "admin")


@pytest.fixture
def media_root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
    return tmp_path


def test_seed_types_exist(db):
    for code, source in (("rundown", "rundown"), ("docform", "docform"), ("doc", "doc")):
        row = type_by_code(code)
        assert row is not None, "迁移未写入内置类型 %s" % code
        assert source_of(code) == source


def test_edit_type_entry_redirects_to_settings(editor_client, db):
    """旧 ?edit_type= 入口统一转到详情页的类型设置。"""
    row = type_by_code("rundown")
    response = editor_client.get("/templates/", {"edit_type": row.id})
    assert response.status_code == 302
    assert response["Location"] == (
        reverse("templates_type", args=["rundown"]) + "?tab=settings")


def test_source_resolution_prefers_type_order_and_explicit_id(editor_client, media_root):
    custom = FormType.objects.create(
        code="audio_form", name="录音登记表", source="rundown", sortno=-1)
    first = save_output_template(
        "audio_form", "docx", "录音版", build_builtin_docx("rundown"), "audio.docx")
    second = save_output_template(
        "rundown", "docx", "标准版", build_builtin_docx("rundown"), "std.docx")

    kinds = source_kinds("rundown")
    assert kinds[0] == custom.code, "排序靠前的类型应优先"
    path, policy = resolve_template_info_for(kinds, "docx")
    assert path == Path(first.file.path), "未指定时应取首个类型默认模板"
    assert policy == "keep"

    path, _ = resolve_template_info_for(kinds, "docx", second.id)
    assert path == Path(second.file.path), "显式模板 id 应优先"
    path, _ = resolve_template_info_for(kinds, "docx", 999999)
    assert path == Path(first.file.path), "无效 id 应回退默认顺序"

    custom.enabled = False
    custom.save(update_fields=["enabled"])
    path, _ = resolve_template_info_for(source_kinds("rundown"), "docx")
    assert path == Path(second.file.path), "停用类型不应参与默认解析"


def test_source_resolution_falls_back_to_legacy_file(editor_client, media_root):
    legacy = template_path("rundown", "docx")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(build_builtin_docx("rundown"))
    path, policy = resolve_template_info_for(source_kinds("rundown"), "docx")
    assert path == legacy
    assert policy == "keep"


def test_create_type_upload_and_fill(editor_client, media_root):
    response = editor_client.post(
        "/templates/?doc=rundown&fmt=docx",
        {"action": "formtype_save", "code": "audio_form", "name": "录音登记表",
         "source": "rundown", "sortno": "-1", "enabled": "1"},
    )
    assert response.status_code == 302
    row = FormType.objects.get(code="audio_form")
    assert row.name == "录音登记表"

    upload = SimpleUploadedFile(
        "audio.docx", build_builtin_docx("rundown"), content_type=DOCX_CONTENT_TYPE)
    response = editor_client.post(
        "/templates/?doc=audio_form&fmt=docx",
        {"action": "file_upload", "kind": "audio_form", "fmt": "docx",
         "name": "录音 Word", "file": upload},
    )
    assert response.status_code == 302
    assert "msg=fileok" in response["Location"]
    tpl = OutputTpl.objects.get(kind="audio_form", fmt="docx")
    assert tpl.is_default
    assert tpl.file.path and tpl.file.path.endswith(".docx")

    page = editor_client.get("/templates/?doc=audio_form&fmt=docx")
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "录音登记表" in html
    assert "录音 Word" in html

    fill = editor_client.get(
        "/templates/?doc=audio_form&fmt=docx&download=test-docx-audio_form")
    assert fill.status_code == 200
    document = Document(BytesIO(fill.content))
    text = "\n".join(p.text for p in document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            text += "\n" + "\n".join(cell.text for cell in row.cells)
    assert "县城新区正式通车" in text, "自定义类型没有套用绑定数据源的示例数据"

    download = editor_client.get(
        "/templates/?doc=audio_form&fmt=docx&download=tpl-%d" % tpl.id)
    assert download.status_code == 200
    assert download.content[:2] == b"PK"


def test_custom_docform_type_is_available_to_print(editor_client, media_root):
    FormType.objects.create(
        code="audit_custom", name="自定义审播单", source="docform", sortno=-1)
    save_output_template(
        "audit_custom", "docx", "自定义审播", build_builtin_docx("docform"), "audit.docx")

    from core.docform_output import _file_tpl_name

    assert _file_tpl_name("docx") == "自定义审播", "按数据源汇总的审播单模板未生效"


def test_custom_rundown_type_is_available_to_export(editor_client, media_root):
    FormType.objects.create(
        code="rundown_custom", name="自定义串联单", source="rundown", sortno=-1)
    save_output_template(
        "rundown_custom", "docx", "自定义版", build_builtin_docx("rundown"), "custom.docx")

    rows = list(output_templates_for(source_kinds("rundown"), "docx"))
    assert rows and rows[0].kind == "rundown_custom"


def test_type_delete_requires_empty_templates(editor_client, media_root):
    row = FormType.objects.create(
        code="tmp_type", name="临时类型", source="rundown", sortno=9)
    save_output_template(
        "tmp_type", "docx", "临时模板", build_builtin_docx("rundown"), "tmp.docx")

    response = editor_client.post(
        "/templates/?doc=tmp_type&fmt=docx",
        {"action": "formtype_delete", "id": str(row.id)})
    assert response.status_code == 302
    assert "msg=typebusy" in response["Location"]
    assert FormType.objects.filter(pk=row.id).exists()

    delete_output_template(OutputTpl.objects.get(kind="tmp_type").id)
    response = editor_client.post(
        "/templates/?doc=tmp_type&fmt=docx",
        {"action": "formtype_delete", "id": str(row.id)})
    assert response.status_code == 302
    assert "msg=typedel" in response["Location"]
    assert not FormType.objects.filter(pk=row.id).exists()


def test_invalid_type_code_is_rejected(editor_client):
    response = editor_client.post(
        "/templates/?doc=rundown&fmt=docx",
        {"action": "formtype_save", "code": "Bad Code", "name": "非法类型",
         "source": "rundown", "sortno": "9"})
    assert response.status_code == 302
    assert "msg=typecode" in response["Location"]
    assert not FormType.objects.filter(name="非法类型").exists()


def test_type_settings_layout_and_daily_rules_split(editor_client, db):
    """方案设置只保留输出方案信息；日常规则与栏目管理已移出输出模板。"""
    rundown = editor_client.get("/templates/type/rundown/?tab=settings&fmt=docx")
    assert rundown.status_code == 200
    html = rundown.content.decode("utf-8")
    for heading in ("基本信息", "节目单格式", "默认版式", "危险操作"):
        assert heading in html, "方案设置缺少分区：%s" % heading
    assert "生成规则" not in html and "栏目字典" not in html
    assert "保存设置" in html

    docform = editor_client.get("/templates/type/docform/?tab=settings&fmt=docx")
    assert docform.status_code == 200
    html = docform.content.decode("utf-8")
    assert "基本信息" in html and "打印格式" in html and "危险操作" in html
    assert "栏目字典" not in html, "栏目管理不应出现在输出方案设置中"


def test_rundown_rules_saved_and_decoupled_from_output_profile(editor_client, db):
    """节目单标题前缀在「节目单设置」维护，不随输出方案切换。"""
    from core import rundown_rules
    from core.models import OutputBinding

    assert rundown_rules.title_prefix() == "{type}{col}"
    response = editor_client.post("/rundown/rules/", {
        "title_prefix": "[{type}]",
        "text_head": "{sitename}{colname}（{date}），时长{duration}，节目单如下。",
        "text_item": "{seq}. {title}",
    })
    assert response.status_code == 302
    assert rundown_rules.title_prefix() == "[{type}]"

    FormType.objects.create(code="alt_style", name="备用方案", source="rundown")
    OutputBinding.objects.create(
        scope=OutputBinding.SCOPE_GLOBAL, profile_code="alt_style"
    )
    assert rd_templates.title_prefix_for_rundown(None) == "[{type}]"


def test_rundown_text_patterns_saved_and_used(editor_client, db):
    """复制节目单模板在节目单设置维护，并用于 /rundown/<id>/text/。"""
    from datetime import date, datetime

    from core import rundown_rules
    from core.models import Rundown, RundownItem

    response = editor_client.post("/rundown/rules/", {
        "title_prefix": "{type}{col}",
        "text_head": "【{colname}】{date} 共 {duration}",
        "text_item": "{seq}、{title}（{dur}）",
    })
    assert response.status_code == 302
    assert rundown_rules.text_patterns() == (
        "【{colname}】{date} 共 {duration}", "{seq}、{title}（{dur}）")

    rundown = Rundown.objects.create(
        rdate=date(2026, 11, 7), title="模板测试", colname="时政",
        create_time=datetime(2026, 11, 7, 8, 0), creator_name="张三",
    )
    RundownItem.objects.create(
        rundown_id=rundown.id, sortno=1, title="第一条",
        duration="1:20", reporter="李四",
    )
    data = editor_client.get("/rundown/%d/text/" % rundown.id).json()
    assert data["text"].startswith("【时政】2026-11-07")
    assert "\r\n1、第一条（1:20）" in data["text"]


def test_rundown_profile_resolution(editor_client, db, media_root):
    """本单方案优先于栏目方案，栏目方案优先于全局默认。"""
    from datetime import date, datetime

    FormType.objects.create(code="col_news", name="新闻栏目组", source="rundown")
    FormType.objects.create(code="col_special", name="专题栏目组", source="rundown")
    base = save_output_template(
        "rundown", "docx", "默认", build_builtin_docx("rundown"), "default.docx")
    news = save_output_template(
        "col_news", "docx", "新闻", build_builtin_docx("rundown"), "news.docx")
    special = save_output_template(
        "col_special", "docx", "专题", build_builtin_docx("rundown"), "special.docx")
    RundownCol.objects.create(name="新闻", template_code="col_news")
    rd = Rundown.objects.create(
        rdate=date(2026, 11, 10), title="方案测试", colname="新闻",
        create_time=datetime(2026, 11, 10, 8, 0))

    path, _ = rd_templates.resolve_for(rd, "docx")
    assert path and path.name == Path(news.file.name).name
    assert rd_templates.profile_code_for(rd) == "col_news"

    rd.template_code = "col_special"
    rd.save(update_fields=["template_code"])
    path, _ = rd_templates.resolve_for(rd, "docx")
    assert path and path.name == Path(special.file.name).name

    rd.template_code = ""
    rd.colname = "不存在"
    rd.save(update_fields=["template_code", "colname"])
    path, _ = rd_templates.resolve_for(rd, "docx")
    assert path and path.name == Path(base.file.name).name


def test_columns_page_and_bindings_separation(editor_client, db):
    from core.models import OutputBinding

    FormType.objects.create(code="col_map", name="映射栏目组", source="rundown")
    response = editor_client.get("/columns/")
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "栏目管理" in html and "默认打印样式" not in html

    legacy = editor_client.get("/templates/columns/")
    assert legacy.status_code == 302 and legacy["Location"] == "/columns/"

    bindings = editor_client.get("/templates/bindings/")
    assert bindings.status_code == 200
    bhtml = bindings.content.decode("utf-8")
    assert "默认版式" in bhtml and "映射栏目组" in bhtml

    editor_client.post("/columns/", {"action": "col_add", "name": "映射栏目"})
    row = RundownCol.objects.get(name="映射栏目")
    assert row.template_code == ""

    mapped = editor_client.post("/templates/bindings/", {
        "action": "binding_column", "column_id": str(row.id),
        "profile_code": "col_map",
    })
    assert mapped.status_code == 302
    row.refresh_from_db()
    assert row.template_code == "col_map"

    editor_client.post("/templates/bindings/", {
        "action": "binding_global", "profile_code": "col_map",
    })
    assert OutputBinding.objects.filter(
        scope=OutputBinding.SCOPE_GLOBAL, profile_code="col_map"
    ).exists()

    editor_client.post("/columns/", {"action": "col_add", "name": "映射栏目二"})
    second = RundownCol.objects.get(name="映射栏目二")
    duplicate = editor_client.post("/columns/", {
        "action": "col_save", "id": str(second.id),
        "name": "映射栏目", "sortno": "1",
    })
    assert duplicate.status_code == 302 and "msg=coldup" in duplicate["Location"]
