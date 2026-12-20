"""中文检索回归：从 tools/regress.py 的 search 组原生化。

关键词只用夹具独占的生僻串，并叠加 2099 年独占日期，避免被真实稿件挤出首页，
也避免 pg_trgm 短词退化时全表扫描。
默认不执行：
    pytest -m realdata --ds=oa.settings_postgres tests/test_search_realdata.py
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlencode

import pytest

from core.models import Doc
from tools.target_user import admin_uid

pytestmark = pytest.mark.realdata

KW = "龘靐齉爩"
DAY = "2099-12-31"


@pytest.fixture
def search_docs(admin_client):
    reporter = admin_uid()
    a = Doc.objects.create(
        title="__pytest_srch_A__ | " + KW,
        content="<p>普通正文</p>",
        reporter_id=reporter,
        platform_id="standard",
        status=0,
        ver=1,
        submitted_at=datetime(2099, 12, 31, 9),
    )
    b = Doc.objects.create(
        title="__pytest_srch_B__ | 普通标题",
        content="<p>今天开展%s应急演练</p>" % KW,
        reporter_id=reporter,
        platform_id="standard",
        status=0,
        ver=1,
        submitted_at=datetime(2099, 12, 31, 10),
    )
    try:
        yield a, b
    finally:
        Doc.objects.filter(id__in=[a.id, b.id]).delete()


def _page(client, params: dict) -> str:
    query = dict(params)
    query.setdefault("from", DAY)
    query.setdefault("to", DAY)
    response = client.get("/search/?" + urlencode(query))
    assert response.status_code == 200
    return response.content.decode("utf-8", "replace")


def test_chinese_hit_and_scope(admin_client, search_docs):
    a, b = search_docs

    both = _page(admin_client, {"q": "1", "keyword": KW})
    assert '/docs/%d/edit/' % a.id in both, "标题命中缺失"
    assert '/docs/%d/edit/' % b.id in both, "正文命中缺失"

    title_only = _page(admin_client, {"q": "1", "keyword": KW, "scope": "title"})
    assert '/docs/%d/edit/' % a.id in title_only
    assert '/docs/%d/edit/' % b.id not in title_only, "仅标题范围误含正文命中"

    body_only = _page(admin_client, {"q": "1", "keyword": KW, "scope": "content"})
    assert '/docs/%d/edit/' % b.id in body_only
    assert '/docs/%d/edit/' % a.id not in body_only, "仅正文范围误含标题命中"

    legacy = _page(admin_client, {"ssxs": "shi", "keyword": KW})
    assert '/docs/%d/edit/' % a.id in legacy, "旧参数 ssxs 兼容性被破坏"


def test_short_ascii_falls_back_to_like(admin_client):
    day = "2099-12-30"
    doc = Doc.objects.create(
        title="__pytest_srch_C__ ddd",
        content="<p>英文短词</p>",
        reporter_id=admin_uid(),
        platform_id="standard",
        status=0,
        ver=1,
        submitted_at=datetime(2099, 12, 30, 9),
    )
    doc_id = doc.id
    try:
        html = _page(admin_client, {"q": "1", "keyword": "dd", "from": day, "to": day})
    finally:
        doc.delete()
    assert '/docs/%d/edit/' % doc_id in html, "英文短词检索不到（应退化 LIKE）"
