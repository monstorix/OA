"""templates 组迁入：动态表单类型工作台、内置模板下载与旧模板清理入口。"""

from __future__ import annotations

import pytest

from tests.support import fetch_ok

pytestmark = pytest.mark.realdata


@pytest.mark.parametrize("doc,extra", [
    ("rundown", "&fmt=docx"), ("docform", "&fmt=xlsx"), ("doc", "&fmt=docx"),
])
def test_workbench_views(admin_client, doc, extra):
    html = fetch_ok(admin_client, "/templates/?doc=%s%s" % (doc, extra))
    assert "文件模板" in html, "%s 缺少文件模板区" % doc
    assert "管理表单类型" in html, "%s 缺少类型管理入口" % doc
    assert "旧版自制表清理" in html, "%s 缺少旧模板清理入口" % doc


@pytest.mark.parametrize("kind,fmt", [("rundown", "docx"), ("docform", "xlsx")])
def test_builtin_template_download(admin_client, kind, fmt):
    response = admin_client.get(
        "/templates/?doc=%s&fmt=%s&download=builtin-%s-%s" % (kind, fmt, fmt, kind))
    assert response.status_code == 200
    assert response.content[:2] == b"PK", "%s 下载的不是 %s" % (kind, fmt)
    assert "filename*=UTF-8" in response["Content-Disposition"], "%s 文件名未编码" % kind


def test_legacy_table_entry_redirects(admin_client):
    response = admin_client.get("/templates/?doc=rundown&path=table")
    assert response.status_code == 302
    assert "legacy=1" in response["Location"]
    assert "msg=legacy" in response["Location"]

    html = fetch_ok(admin_client, "/templates/?doc=rundown&legacy=1")
    assert "旧版自制表清理" in html
    assert "清理全部旧自制表" in html


def test_type_editor_auto_opens(admin_client):
    html = fetch_ok(admin_client, "/templates/?doc=rundown&new_type=1")
    assert "data-auto-open" in html, "新建表单类型对话框未自动打开"
    assert 'id="typeEditor"' in html, "缺少表单类型编辑对话框"


def test_default_template_priority_and_fallback(admin_client):
    """旧自制表的显式默认仍优先于「第一条」，设置/取消可逆（不再经工作台 UI）。"""
    from core import tpldefault
    from core.models import RundownTpl
    from core.rd_common import _template_for

    tpls = list(RundownTpl.objects.order_by("id")[:2])
    if len(tpls) < 2:
        pytest.skip("串联单模板不足 2 套")
    first_id, second_id = tpls[0].id, tpls[1].id
    before = tpldefault.get_default_id("rundown")
    try:
        tpldefault.set_default_id("rundown", second_id)
        assert _template_for(0)["id"] == second_id, "未指定模板时没选默认模板"

        tpldefault.clear_default("rundown")
        assert _template_for(0)["id"] == first_id, "取消默认后没回退到第一条"
    finally:
        if before:
            tpldefault.set_default_id("rundown", before)
        else:
            tpldefault.clear_default("rundown")
