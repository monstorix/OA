"""真实库页面回归的 pytest 试点：从 tools/regress.py 的 pages 组迁入。

默认不执行（pytest.ini 已 -m "not realdata"）；在可访问真实库的环境里：
    pytest -m realdata tests/test_pages_realdata.py
"""

from __future__ import annotations

import pytest

from tests.support import assert_no_legacy, fetch_ok

pytestmark = pytest.mark.realdata

STATIC_PATHS = [
    "/docs/", "/docs/new/", "/search/", "/scores/", "/tags/",
    "/tags/rules/", "/tags/maint/", "/rundown/",
    "/templates/", "/templates/bindings/", "/columns/", "/users/", "/site/", "/myinfo/",
    "/manage/", "/docs/recycle/", "/docs/archive/",
    "/api-tokens/", "/api-tokens/new/", "/api/",
]


@pytest.mark.parametrize("path", STATIC_PATHS)
def test_page_renders_without_legacy_markup(admin_client, path):
    html = fetch_ok(admin_client, path)
    assert_no_legacy(html, path)


def test_home_redirects_to_docs(admin_client):
    response = admin_client.get("/", follow=False)
    assert response.status_code == 302
    assert response["Location"].startswith("/docs/")


def test_navigation_has_top_and_subnav(admin_client):
    html = fetch_ok(admin_client, "/docs/")
    assert "app-nav-top" in html
    assert "app-subnav" in html
    assert 'aria-current="page"' in html
