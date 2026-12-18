"""paging 组迁入：检索翻页、命中高亮与越界页码回落。"""

from __future__ import annotations

import re
from datetime import datetime

import pytest

from core.models import Doc

pytestmark = pytest.mark.realdata

MARKER = "__pytest_page__"


@pytest.fixture
def paged_docs(admin_client):
    """造 22 篇夹具稿（每页 20），验证第 2 页与第 1 页不重叠。"""
    Doc.objects.filter(title__startswith=MARKER).delete()
    for index in range(22):
        Doc.objects.create(
            title="%s%02d" % (MARKER, index),
            content="<p>分页夹具</p>",
            platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
        )
    try:
        yield
    finally:
        Doc.objects.filter(title__startswith=MARKER).delete()


def _page_ids(html: str) -> set[str]:
    return set(re.findall(r"%s(\d{2})" % MARKER, html))


def test_paging_advances(admin_client, paged_docs):
    """页码被重置为 1 时两页内容会重叠：这是本组要防住的真实缺陷。"""
    url = "/search/?ssxs=shi&keyword=%s" % MARKER
    first = _page_ids(admin_client.get(url).content.decode("utf-8", "replace"))
    second = _page_ids(admin_client.get(url + "&iPageNum=2").content.decode("utf-8", "replace"))
    assert first, "第 1 页为空"
    assert second, "第 2 页为空（翻页未生效）"
    assert not (first & second), "两页内容重叠：页码被重置，翻页无效"


def test_keyword_highlighted(admin_client, paged_docs):
    """命中关键字必须在标题里高亮，且高亮片段不能被转义。"""
    html = admin_client.get("/search/?q=1&keyword=%s" % MARKER).content.decode("utf-8", "replace")
    assert "<mark>" in html, "检索结果未高亮命中关键字"
    assert "&lt;mark&gt;" not in html, "高亮片段被当成普通文本转义了"


def test_out_of_range_page_falls_back_to_last(admin_client, paged_docs):
    html = admin_client.get(
        "/search/?ssxs=shi&keyword=%s&iPageNum=99" % MARKER
    ).content.decode("utf-8", "replace")
    assert _page_ids(html), "越界页码应回落到末页而不是空"
