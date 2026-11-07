"""templates 组迁入：模板工作台四种视图、内置模板下载、新建/复制与默认模板。"""

from __future__ import annotations

import pytest

from tests.support import fetch_ok

pytestmark = pytest.mark.realdata


@pytest.mark.parametrize("doc,path,extra", [
    ("rundown", "table", ""), ("docform", "table", ""),
    ("rundown", "file", "&fmt=docx"), ("docform", "file", "&fmt=xlsx"),
])
def test_workbench_views(admin_client, doc, path, extra):
    html = fetch_ok(admin_client, "/templates/?doc=%s&path=%s%s" % (doc, path, extra))
    assert "文件模板" in html, "%s/%s 缺少路径切换" % (doc, path)
    assert "自制表" in html, "%s/%s 缺少路径切换" % (doc, path)


@pytest.mark.parametrize("kind,fmt", [("rundown", "docx"), ("docform", "xlsx")])
def test_builtin_template_download(admin_client, kind, fmt):
    response = admin_client.get(
        "/templates/?doc=%s&path=file&fmt=%s&download=builtin-%s-%s" % (kind, fmt, fmt, kind))
    assert response.status_code == 200
    assert response.content[:2] == b"PK", "%s 下载的不是 %s" % (kind, fmt)
    assert "filename*=UTF-8" in response["Content-Disposition"], "%s 文件名未编码" % kind


def test_new_dialog_auto_opens(admin_client):
    html = fetch_ok(admin_client, "/templates/?doc=rundown&path=table&new=1")
    assert "data-auto-open" in html, "新建对话框未自动打开"
    assert 'id="tplEditor"' in html, "缺少编辑对话框"
    html2 = fetch_ok(admin_client, "/templates/?doc=docform&path=table&new=1")
    assert "rowdef" in html2, "审播单表单缺少行定义"


def test_default_template_priority_and_fallback(admin_client):
    """显式默认优先于「第一条」，设置/取消可逆。"""
    from core import tpldefault
    from core.models import RundownTpl
    from core.rd_common import _template_for

    tpls = list(RundownTpl.objects.order_by("id")[:2])
    if len(tpls) < 2:
        pytest.skip("串联单模板不足 2 套")
    first_id, second_id = tpls[0].id, tpls[1].id
    before = tpldefault.get_default_id("rundown")
    try:
        response = admin_client.post("/templates/?doc=rundown&path=table",
                                     {"action": "set_default", "kind": "rundown",
                                      "id": str(second_id)})
        assert response.status_code in (200, 302)
        assert tpldefault.get_default_id("rundown") == second_id, "默认模板未落库"
        html = fetch_ok(admin_client, "/templates/?doc=rundown&path=table")
        assert "取消默认" in html, "列表未显示「取消默认」（默认未生效）"
        assert _template_for(0)["id"] == second_id, "未指定模板时没选默认模板"

        response = admin_client.post("/templates/?doc=rundown&path=table",
                                     {"action": "clear_default", "kind": "rundown"})
        assert response.status_code in (200, 302)
        assert tpldefault.get_default_id("rundown") == 0, "取消默认未生效"
        assert _template_for(0)["id"] == first_id, "取消默认后没回退到第一条"
    finally:
        if before:
            tpldefault.set_default_id("rundown", before)
        else:
            tpldefault.clear_default("rundown")


def test_copy_prefills_with_zero_id(admin_client):
    """复制弹层预填但 id 置 0；保存即新建，不覆盖原模板。"""
    from core.common import to_int
    from core.models import DocformTpl, RundownTpl
    from core.template_views import COL_KEYS

    tpl = RundownTpl.objects.order_by("id").first()
    ftpl = DocformTpl.objects.order_by("id").first()
    if tpl is None and ftpl is None:
        pytest.skip("库内没有模板")

    if tpl is not None:
        html = fetch_ok(admin_client, "/templates/?doc=rundown&path=table&copy=%d" % tpl.id)
        assert "data-auto-open" in html, "复制没有自动打开弹层"
        assert 'name="id" value="0"' in html, "复制时 id 没有置 0（保存会覆盖原模板）"
        assert "（副本）" in html, "复制没有预填「（副本）」名称"
        assert "复制串联单模板" in html, "弹层标题没标记为复制"

        selected = [key for key in COL_KEYS if key in (tpl.cols or "").split(",")]
        payload = {
            "action": "rundown_save", "id": "0", "name": "__pytest_copy__",
            "scope": str(to_int(tpl.scope, 0)), "headtext": tpl.headtext or "",
            "signline": tpl.signline or "", "paper": str(to_int(tpl.paper, 0)),
            "titleprefix": tpl.titleprefix or "", "remark": "",
        }
        for key in selected:
            payload["col_" + key] = "1"
        before = RundownTpl.objects.count()
        try:
            response = admin_client.post("/templates/?doc=rundown&path=table", payload)
            assert response.status_code in (200, 302)
            assert RundownTpl.objects.count() == before + 1, "复制保存没有新增模板"
            new = RundownTpl.objects.filter(name="__pytest_copy__").first()
            assert new is not None, "复制的新模板未落库"
            expected = ",".join(selected) if selected else ",".join(COL_KEYS)
            assert (new.cols or "") == expected, "复制后列定义不一致：%s" % new.cols
        finally:
            RundownTpl.objects.filter(name="__pytest_copy__").delete()

    if ftpl is not None:
        html = fetch_ok(admin_client, "/templates/?doc=docform&path=table&copy=%d" % ftpl.id)
        assert "复制审播单模板" in html, "审播单复制弹层标题不对"
        assert 'name="id" value="0"' in html, "审播单复制时 id 没有置 0"
