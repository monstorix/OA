"""串联单全局列表：跨日期、筛选、排序、分页与按筛选导出。"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client

from core import rbac
from core.models import OAUser, Rundown, RundownItem

pytestmark = pytest.mark.integration


@pytest.fixture
def editor_client(db):
    user = OAUser.objects.create(username="__rd_list_editor__")
    rbac.set_user_group(user.id, "admin")
    rbac.bust_cache()
    store = SessionStore()
    store["uid"] = user.id
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _make(title: str, rdate: date, *, colname: str = "时政", items: int = 0) -> Rundown:
    rundown = Rundown.objects.create(
        rdate=rdate,
        title=title,
        colname=colname,
        create_time=datetime(2026, 11, 7, 8, 0),
        creator_name="张三",
    )
    for index in range(items):
        RundownItem.objects.create(
            rundown_id=rundown.id,
            sortno=index + 1,
            title="%s-条目%d" % (title, index + 1),
            reporter="李四",
            duration="1:00",
        )
    return rundown


def test_list_is_global_and_filters_by_date_and_keyword(editor_client, db):
    old = _make("十月回顾", date(2026, 10, 1), colname="专题")
    fresh = _make("今日要闻", date(2026, 11, 7), colname="时政")

    html = editor_client.get("/rundown/").content.decode("utf-8")
    assert old.title in html and fresh.title in html, "默认列表应跨日期展示全部串联单"

    ranged = editor_client.get("/rundown/", {
        "from": "2026-11-01", "to": "2026-11-30"}).content.decode("utf-8")
    assert fresh.title in ranged and old.title not in ranged

    keyword = editor_client.get("/rundown/", {"kw": "十月"}).content.decode("utf-8")
    assert old.title in keyword and fresh.title not in keyword

    column = editor_client.get("/rundown/", {"col": "时政"}).content.decode("utf-8")
    assert fresh.title in column and old.title not in column


def test_list_sorts_by_item_count(editor_client, db):
    small = _make("少条目", date(2026, 11, 6), items=1)
    big = _make("多条目", date(2026, 11, 7), items=3)

    html = editor_client.get("/rundown/", {
        "sort": "items", "dir": "desc"}).content.decode("utf-8")
    assert html.index(big.title) < html.index(small.title)


def test_list_paginates(editor_client, db):
    for index in range(25):
        _make("批量-%02d" % index, date(2026, 11, 1))

    first = editor_client.get("/rundown/").content.decode("utf-8")
    assert "共 25 份" in first and "第 1 / 2 页" in first

    second = editor_client.get("/rundown/", {"page": "2"}).content.decode("utf-8")
    assert "第 2 / 2 页" in second
    assert "批量-24" in first and "批量-24" not in second
    assert "批量-00" in second and "批量-00" not in first


def test_export_follows_current_filter(editor_client, db):
    _make("范围内", date(2026, 11, 7), items=1)
    _make("范围外", date(2026, 10, 1), items=1)

    response = editor_client.get("/rundown/export/", {
        "from": "2026-11-01", "to": "2026-11-30", "fmt": "txt", "shape": "merge"})
    assert response.status_code == 200
    text = response.content.decode("utf-8-sig")
    assert "范围内-条目1" in text
    assert "范围外-条目1" not in text

    all_rows = editor_client.get("/rundown/export/", {
        "filtered": "1", "fmt": "txt", "shape": "merge"})
    assert all_rows.status_code == 200
    all_text = all_rows.content.decode("utf-8-sig")
    assert "范围内-条目1" in all_text and "范围外-条目1" in all_text


def test_batch_actions_appear_only_with_selection(editor_client, db):
    """与稿件库对齐：勾选后出现批量条，表头有全选框，搜索在排序器旁。"""
    _make("常驻批量", date(2026, 11, 7))
    html = editor_client.get("/rundown/").content.decode("utf-8")
    assert html.count('id="rdBar"') == 1
    assert 'class="card card-body d-none mb-3" id="rdBar"' in html, "批量条应默认隐藏"
    assert "导出筛选结果" in html
    assert 'id="rdBatchActions"' not in html, "批量动作不应再拆成第二个区域"
    assert 'id="rdBatchBtn"' not in html
    assert "退出批量" not in html
    assert 'id="rxFrom"' not in html, "批量条不应重复实现日期筛选"
    assert 'id="rdAll"' in html, "表头缺全选框"
    assert 'placeholder="搜索标题 / 栏目"' in html, "搜索框应在表头排序器旁"
    assert 'class="check rd-sel"' in html


def test_append_options_support_filters(editor_client, db):
    """“加入串联单”候选支持关键字 / 日期 / 栏目筛选，默认最近 50 份。"""
    _make("近单", date(2026, 11, 7), colname="时政", items=2)
    _make("旧单", date(2026, 10, 1), colname="专题")

    data = editor_client.get("/rundown/options/").json()
    assert [item["title"] for item in data["items"]] == ["近单", "旧单"]
    assert data["items"][0]["rdate"] == "2026-11-07"
    assert data["items"][0]["items"] == 2
    assert "时政" in data["columns"]

    ranged = editor_client.get("/rundown/options/", {
        "from": "2026-11-01", "to": "2026-11-30"}).json()
    assert [item["title"] for item in ranged["items"]] == ["近单"]

    column = editor_client.get("/rundown/options/", {"col": "专题"}).json()
    assert [item["title"] for item in column["items"]] == ["旧单"]

    keyword = editor_client.get("/rundown/options/", {"kw": "近"}).json()
    assert [item["title"] for item in keyword["items"]] == ["近单"]


def test_edit_returns_to_filtered_list(editor_client, db):
    rundown = _make("返回筛选", date(2026, 11, 7))
    next_url = "/rundown/?sort=id&dir=asc&page=2"
    escaped = next_url.replace("&", "&amp;")
    html = editor_client.get(
        "/rundown/%d/edit/" % rundown.id, {"next": next_url}).content.decode("utf-8")
    assert 'href="%s"' % escaped in html
    assert 'name="next" value="%s"' % escaped in html
