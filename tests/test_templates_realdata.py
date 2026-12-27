"""templates 组迁入：输出模板与内置模板下载。"""

from __future__ import annotations

import pytest

from tests.support import fetch_ok

pytestmark = pytest.mark.realdata


@pytest.mark.parametrize("doc,extra", [
    ("rundown", "&fmt=docx"), ("docform", "&fmt=xlsx"), ("doc", "&fmt=docx"),
])
def test_workbench_views(admin_client, doc, extra):
    html = fetch_ok(admin_client, "/templates/?doc=%s%s" % (doc, extra))
    assert "模板文件" in html, "%s 缺少模板文件区" % doc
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
    assert "data-auto-open" in html, "新建输出方案对话框未自动打开"
    assert 'id="typeEditor"' in html, "缺少输出方案编辑对话框"
