"""templates 组迁入：动态表单类型工作台与内置模板下载。"""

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
    assert "令牌手册" in html, "%s 缺少令牌手册入口" % doc


@pytest.mark.parametrize("kind,fmt", [("rundown", "docx"), ("docform", "xlsx")])
def test_builtin_template_download(admin_client, kind, fmt):
    response = admin_client.get(
        "/templates/?doc=%s&fmt=%s&download=builtin-%s-%s" % (kind, fmt, fmt, kind))
    assert response.status_code == 200
    assert response.content[:2] == b"PK", "%s 下载的不是 %s" % (kind, fmt)
    assert "filename*=UTF-8" in response["Content-Disposition"], "%s 文件名未编码" % kind


def test_type_editor_auto_opens(admin_client):
    html = fetch_ok(admin_client, "/templates/?doc=rundown&new_type=1")
    assert "data-auto-open" in html, "新建表单类型对话框未自动打开"
    assert 'id="typeEditor"' in html, "缺少表单类型编辑对话框"
