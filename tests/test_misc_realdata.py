"""misc 组迁入：keepalive、兼容路由、全局 404、导出附件、IE 承接、
管理概览与模板列表。纯静态门禁（BS6 红线 / 表单接线）在 test_frontend_bs6 与
test_form_wiring。
"""

from __future__ import annotations

import pytest
from django.conf import settings
from django.test import Client, override_settings

from core.models import Doc, DocformTpl
from tests.support import fetch_ok

pytestmark = pytest.mark.realdata


def test_keepalive_semantics(admin_client):
    response = admin_client.get("/keepalive/")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert "no-store" in response["Cache-Control"]
    if settings.LEGACY_ASP_ROUTES:
        anon = Client(HTTP_HOST="localhost").get("/keepalive.asp")
        assert anon.json() == {"ok": False}


@pytest.mark.skipif(not settings.LEGACY_ASP_ROUTES, reason="OA_LEGACY_ASP=0，兼容路由已撤")
def test_legacy_asp_routes(admin_client):
    response = admin_client.get("/register.asp", follow=False)
    assert response.status_code == 302
    assert response["Location"].startswith("/register/")
    keep = admin_client.get("/keepalive.asp")
    assert keep.status_code == 200
    assert keep.json() == {"ok": True}


def test_global_404_uses_brand_page(admin_client):
    with override_settings(DEBUG=False):
        response = admin_client.get("/__no_such_page__/")
    assert response.status_code == 404
    html = response.content.decode("utf-8", "replace")
    assert "没有找到这个页面" in html, "未使用品牌化 404 页"
    assert "Traceback" not in html, "404 页泄露了异常堆栈"


def test_exports_are_attachments(admin_client):
    doc = Doc.objects.order_by("-id").first()
    if doc is None:
        pytest.skip("库内没有稿件可导出")
    cases = [
        ("/docform/xlsx/?ids=%d" % doc.id, "spreadsheetml"),
        ("/docform/print/?ids=%d&dl=1" % doc.id, "html"),
        ("/scores/report/?month=2026-11", "spreadsheetml"),
    ]
    for path, kind in cases:
        response = admin_client.get(path)
        assert response.status_code == 200, "%s 返回 %s" % (path, response.status_code)
        disposition = response.get("Content-Disposition", "")
        assert "attachment" in disposition, "%s 不是附件" % path
        assert "filename*=UTF-8" in disposition, "%s 缺 UTF-8 文件名" % path
        assert kind in response["Content-Type"], "%s Content-Type=%s" % (path, response["Content-Type"])


def test_legacy_browser_gate(admin_client):
    """IE / 旧 EdgeHTML：就地渲染承接页（200，不跳转），并有 force 出口。"""
    ie_ua = "Mozilla/5.0 (Windows NT 6.1; WOW64; Trident/7.0; rv:11.0) like Gecko"
    ie = Client(HTTP_HOST="localhost", HTTP_USER_AGENT=ie_ua)
    response = ie.get("/docs/")
    html = response.content.decode("utf-8", "replace")
    assert response.status_code == 200
    assert "浏览器版本过旧" in html
    assert "force=1" in html
    assert "浏览器版本过旧" not in ie.get("/docs/?force=1").content.decode("utf-8", "replace")
    modern = Client(HTTP_HOST="localhost").get("/docs/").content.decode("utf-8", "replace")
    assert "浏览器版本过旧" not in modern, "现代浏览器被误拦"


def test_manage_page_shows_version_environment(admin_client):
    html = fetch_ok(admin_client, "/manage/")
    assert "版本与运行环境" in html
    assert "v%s" % settings.APP_VERSION in html
    assert "静态资源" in html and "表数量" in html


def test_migrate_route_is_retired(admin_client):
    """迁移页已命令化（manage.py migratelegacy），Web 入口不应残留路由。"""
    assert admin_client.get("/migrate/").status_code == 404


def test_templates_page_renders(admin_client):
    if not DocformTpl.objects.exists():
        pytest.skip("库内没有模板")
    html = fetch_ok(admin_client, "/templates/")
    assert "app-page-title" in html and "模板" in html
