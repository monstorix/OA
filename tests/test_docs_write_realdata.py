"""稿件写流程 + 导出回归：从 tools/regress.py 的 docs 组迁入。

默认不执行；在可访问真实库的环境里：
    pytest -m realdata tests/test_docs_write_realdata.py

所有写操作都用固定标题并自清理；删除用例只做软删，teardown 再硬清理。
"""

from __future__ import annotations

import io
import zipfile
from datetime import datetime

import pytest

from core.models import Doc, DocRevision, Tag
from tools.target_user import admin_uid

pytestmark = pytest.mark.realdata

TITLE = "__pytest_doc__"
RELATED_TABLES = (
    "doc_tags", "doc_reporters", "doc_revisions",
    "doc_edit_locks", "doc_edit_tab_locks",
)


def _cleanup_docs() -> None:
    from django.db import connection

    ids = list(Doc.objects.filter(title=TITLE).values_list("id", flat=True))
    if not ids:
        return
    placeholders = ",".join(["%s"] * len(ids))
    with connection.cursor() as cur:
        for table in RELATED_TABLES:
            try:
                cur.execute(
                    "DELETE FROM %s WHERE doc_id IN (%s)" % (table, placeholders), ids
                )
            except Exception:  # noqa: BLE001
                pass
        cur.execute("DELETE FROM doc WHERE id IN (%s)" % placeholders, ids)


@pytest.fixture
def first_tag():
    """取一个可挂到稿件上的标签。

    kind=1 是「类型」标签（由单独的类型控件维护），保存时
    `_filter_tag_ids` 会把它过滤掉；测试必须选非类型标签。
    """
    return (Tag.objects.exclude(kind=1).order_by("id").first()
            or Tag.objects.order_by("id").first())


@pytest.fixture
def regress_doc(admin_client, first_tag):
    """新建一篇可识别的稿件，测试结束硬清理（含软删场景）。"""
    _cleanup_docs()
    payload = {
        "DocTitle": TITLE,
        "EditorContent": "<p>regress body</p>",
        "doctype": "0",
        "gjdata": "",
        "status": "0",
    }
    if first_tag:
        payload["tagid"] = [str(first_tag.id)]
    response = admin_client.post("/docs/save/0/", payload)
    assert response.status_code in (200, 302), "保存返回 %s" % response.status_code
    doc = Doc.objects.filter(title=TITLE).order_by("-id").first()
    assert doc is not None, "稿件未落库"
    try:
        yield doc
    finally:
        _cleanup_docs()


def test_create_persists(regress_doc):
    assert regress_doc.id
    assert regress_doc.title == TITLE


def test_tag_assignment_persists(admin_client, regress_doc, first_tag):
    if not first_tag:
        pytest.skip("库内没有标签可测")
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT tag_id FROM doc_tags WHERE doc_id=%s", [regress_doc.id])
        tags = [row[0] for row in cur.fetchall()]
    assert tags == [first_tag.id]


def test_edit_page_renders_body(admin_client, regress_doc):
    html = admin_client.get("/docs/%d/edit/" % regress_doc.id).content.decode("utf-8")
    assert "regress body" in html


def test_revision_panel_renders(admin_client, regress_doc):
    """有修订记录时编辑页必须能渲染（曾因常量被误删导致 500）。"""
    DocRevision.objects.filter(doc_id=regress_doc.id).delete()
    DocRevision.objects.create(
        doc_id=regress_doc.id,
        ver=1,
        editor_id=admin_uid(),
        editor_name="__pytest__",
        edit_time=datetime.now(),
        diff_html="I\x1f回归新增行",
        content="",
    )
    try:
        html = admin_client.get("/docs/%d/edit/" % regress_doc.id).content.decode("utf-8")
        history_html = admin_client.get(
            "/docs/%d/history/" % regress_doc.id
        ).content.decode("utf-8")
    finally:
        DocRevision.objects.filter(doc_id=regress_doc.id).delete()
    assert "docSideTab-records" in html and "doc-history-entry" not in html
    assert 'id="docHistoryModal"' not in html
    assert "/docs/%d/history/" % regress_doc.id in html
    assert "修改记录" in history_html and "时间线" in history_html
    assert "回归新增行" in history_html


def test_export_single_docx(admin_client):
    response = admin_client.post(
        "/docs/export/docx/",
        {
            "DocTitle": TITLE,
            "EditorContent": "<p>导出正文</p><table><tr><td>1</td></tr></table>",
        },
    )
    assert response.status_code == 200
    assert response["Content-Disposition"].endswith(".docx")

    from docx import Document

    document = Document(io.BytesIO(response.content))
    assert any("导出正文" in p.text for p in document.paragraphs)
    assert document.tables


def test_batch_download_is_zip_of_docx(admin_client, regress_doc):
    response = admin_client.get("/docs/batch/download/?ids=%d" % regress_doc.id)
    assert response.status_code == 200
    payload = (
        b"".join(response.streaming_content)
        if getattr(response, "streaming", False) else response.content
    )
    archive = zipfile.ZipFile(io.BytesIO(payload))
    names = archive.namelist()
    assert names and names[0].endswith(".docx")

    from docx import Document

    Document(io.BytesIO(archive.read(names[0])))


def test_batch_attach_tag(admin_client, regress_doc, first_tag):
    if not first_tag:
        pytest.skip("库内没有标签可测")
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("DELETE FROM doc_tags WHERE doc_id=%s", [regress_doc.id])
    response = admin_client.post(
        "/docs/batch/tag/",
        {"ids": str(regress_doc.id), "tagid": str(first_tag.id), "next": "/docs/"},
    )
    assert response.status_code in (200, 302)
    with connection.cursor() as cur:
        cur.execute("SELECT tag_id FROM doc_tags WHERE doc_id=%s", [regress_doc.id])
        tags = [row[0] for row in cur.fetchall()]
    assert tags == [first_tag.id]


def test_review_approves(admin_client, regress_doc):
    response = admin_client.post("/docs/%d/review/1/" % regress_doc.id, {})
    assert response.status_code in (200, 302)
    regress_doc.refresh_from_db()
    assert int(regress_doc.status) == 1


def test_delete_moves_to_recycle_bin(admin_client, regress_doc):
    response = admin_client.post("/docs/%d/delete/" % regress_doc.id, {})
    assert response.status_code in (200, 302)
    regress_doc.refresh_from_db()
    assert regress_doc.deleted_at is not None
    listing = admin_client.get("/docs/").content.decode("utf-8", "replace")
    assert TITLE not in listing
