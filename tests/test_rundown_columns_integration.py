# -*- coding: utf-8 -*-
"""77 号栏目信息架构：条目级多栏目、重播溯源、筛选/统计/API 口径与稿件分类栏目。"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client

from core import columns as column_service
from core import rbac
from core.auth import populate_session
from core.models import (
    Doc, DocTag, FormType, OAUser, Rundown, RundownCol, RundownItem,
    RundownItemColumn, Tag,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def editor_client(db):
    user = OAUser.objects.create(username="__rd_col_editor__")
    rbac.set_user_group(user.id, "admin")
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, user)
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _make(title: str, rdate: date, colname: str = "") -> Rundown:
    return Rundown.objects.create(
        rdate=rdate, title=title, colname=colname,
        create_time=datetime(2026, 12, 20, 8, 0), creator_name="张三",
    )


def _row_payload(item: RundownItem, **overrides) -> dict:
    payload = {
        "rn_%d_col" % item.id: item.colname or "",
        "rn_%d_title" % item.id: item.title or "",
        "rn_%d_rep" % item.id: item.reporter or "",
        "rn_%d_dur" % item.id: item.duration or "",
        "rn_%d_src" % item.id: item.source or "",
        "rn_%d_rem" % item.id: item.remark or "",
    }
    payload.update(overrides)
    return payload


def test_item_columns_multi_and_primary(editor_client, db):
    """同一条目可挂多个栏目（主 + 附加）；再保存为单栏目时替换；默认栏目不回溯。"""
    column_service.ensure_column("时政")
    column_service.ensure_column("头条")
    column_service.ensure_column("新默认")
    rd = _make("多栏目单", date(2026, 12, 21), colname="时政")
    item = RundownItem.objects.create(rundown_id=rd.id, sortno=1, title="条目")

    resp = editor_client.post(
        "/rundown/%d/items/save/" % rd.id,
        {
            "rowOrder": str(item.id),
            **_row_payload(item, **{
                "rn_%d_col" % item.id: "时政",
                "rn_%d_addcol" % item.id: ["头条"],
            }),
        },
    )
    assert resp.status_code == 302
    links = list(
        RundownItemColumn.objects.filter(item_id=item.id).order_by("sortno")
    )
    assert [(l.column.name, l.is_primary) for l in links] == [
        ("时政", True), ("头条", False)
    ]
    item.refresh_from_db()
    assert item.colname == "时政"

    # 再保存：只留主栏目「头条」，附加被清掉
    resp = editor_client.post(
        "/rundown/%d/items/save/" % rd.id,
        {
            "rowOrder": str(item.id),
            **_row_payload(item, **{"rn_%d_col" % item.id: "头条"}),
        },
    )
    assert resp.status_code == 302
    links = list(RundownItemColumn.objects.filter(item_id=item.id))
    assert [(l.column.name, l.is_primary) for l in links] == [("头条", True)]

    # 改整单默认栏目不影响已有条目
    column_service.set_rundown_default(rd, "新默认")
    item.refresh_from_db()
    assert item.colname == "头条"
    assert column_service.item_columns(item) == ["头条"]

    # 显式「应用到全部条目」才覆盖
    n = column_service.apply_column_to_items(rd, "新默认")
    assert n == 1
    item.refresh_from_db()
    assert item.colname == "新默认"
    assert column_service.item_columns(item) == ["新默认"]


def test_projection_prefix_from_item_column_not_doc_classification(editor_client, db):
    """打印前缀与 {i_columns} 由条目栏目生成；稿件分类栏目不再拼前缀。"""
    from core.rd_projection import build_items

    FormType.objects.filter(code="rundown").update(title_prefix="{type}{col}")
    column_service.ensure_column("播出栏目")
    column_service.ensure_column("附加栏目")
    column_service.ensure_column("分类栏目")
    type_tag = Tag.objects.create(name="__col_type__", kind=2)
    classify_tag = Tag.objects.get(name="分类栏目", kind=4)
    user = OAUser.objects.first()
    doc = Doc.objects.create(
        title="栏目前缀测试", submitted_at=datetime(2026, 12, 21, 9, 0),
        platform_id="standard", reporter_id=user.id if user else None,
        status=0, ver=1, row_ver=1,
    )
    DocTag.objects.create(doc_id=doc.id, tag_id=type_tag.id)
    DocTag.objects.create(doc_id=doc.id, tag_id=classify_tag.id)
    rd = _make("前缀单", date(2026, 12, 21), colname="播出栏目")
    item = RundownItem.objects.create(
        rundown_id=rd.id, sortno=1, item_type=0, doc_id=doc.id, title="栏目前缀测试",
    )
    column_service.set_item_columns(item, ["播出栏目", "附加栏目"], primary="播出栏目")
    items = build_items(rd, rows=[{
        "id": item.id, "sortno": 1, "item_type": 0, "doc_id": doc.id,
        "colname": "播出栏目", "colnames": ["播出栏目", "附加栏目"],
        "title": "栏目前缀测试", "reporter": "", "duration": "",
        "planned_duration_seconds": None, "source": "", "remark": "",
    }])
    assert items[0]["{i_colname}"] == "播出栏目"
    assert items[0]["{i_columns}"] == "播出栏目、附加栏目"
    assert items[0]["{i_title}"] == "【__col_type__】【播出栏目】栏目前缀测试"
    assert "分类栏目" not in items[0]["{i_title}"]


def test_rundown_list_filter_matches_item_columns_and_shows_count(editor_client, db):
    """列表栏目筛选匹配 默认栏目 ∪ 条目栏目；行展示主栏目 +N。"""
    column_service.ensure_column("专题")
    column_service.ensure_column("时政")
    via_item = _make("条目栏目单", date(2026, 12, 22), colname="专题")
    item = RundownItem.objects.create(rundown_id=via_item.id, sortno=1, title="x")
    column_service.set_item_columns(item, ["时政", "专题"], primary="时政")
    _make("默认栏目单", date(2026, 12, 21), colname="时政")
    _make("无关单", date(2026, 12, 20), colname="专题")

    html = editor_client.get("/rundown/", {"col": "时政"}).content.decode("utf-8")
    assert "条目栏目单" in html and "默认栏目单" in html and "无关单" not in html

    html2 = editor_client.get("/rundown/", {"col": "专题"}).content.decode("utf-8")
    assert "条目栏目单" in html2 and "无关单" in html2 and "默认栏目单" not in html2

    listing = editor_client.get("/rundown/").content.decode("utf-8")
    assert "时政" in listing and "+1" in listing


def test_replay_creates_item_with_replay_of_and_target_column(editor_client, db):
    """重播：在目标节目单新建条目，写 replay_of 与目标栏目；不改原条目/稿件。"""
    column_service.ensure_column("时政")
    column_service.ensure_column("晚间新闻")
    src_rd = _make("来源单", date(2026, 12, 21), colname="时政")
    dst_rd = _make("目标单", date(2026, 12, 22), colname="晚间新闻")
    src_item = RundownItem.objects.create(
        rundown_id=src_rd.id, sortno=1, item_type=1, title="重播条目",
        reporter="李四", duration="2:00", source="自采", remark="首播",
    )
    column_service.set_item_columns(src_item, ["时政"], primary="时政")
    resp = editor_client.post(
        "/rundown/%d/items/%d/replay/" % (src_rd.id, src_item.id),
        {"target_rd": str(dst_rd.id)},
    )
    assert resp.status_code == 200 and resp.json()["ok"]
    new_item = RundownItem.objects.get(pk=resp.json()["item_id"])
    assert new_item.rundown_id == dst_rd.id
    assert new_item.replay_of_id == src_item.id
    assert new_item.title == "重播条目" and new_item.reporter == "李四"
    assert new_item.colname == "晚间新闻"
    assert column_service.item_columns(new_item) == ["晚间新闻"]
    src_item.refresh_from_db()
    assert src_item.colname == "时政"

    # 指定目标栏目
    resp2 = editor_client.post(
        "/rundown/%d/items/%d/replay/" % (src_rd.id, src_item.id),
        {"target_rd": str(dst_rd.id), "colname": "时政"},
    )
    assert resp2.json()["ok"]
    item3 = RundownItem.objects.get(pk=resp2.json()["item_id"])
    assert column_service.item_columns(item3) == ["时政"]
    assert item3.sortno > new_item.sortno

    # 目标锁定 → 423
    dst_rd.locked = True
    dst_rd.save(update_fields=["locked"])
    denied = editor_client.post(
        "/rundown/%d/items/%d/replay/" % (src_rd.id, src_item.id),
        {"target_rd": str(dst_rd.id)},
    )
    assert denied.status_code == 423


def test_column_dictionary_usage_and_disable(editor_client, db):
    """栏目字典：使用数按条目/节目单/稿件分类统计；有引用时删除转停用，可再启用。"""
    col, _ = column_service.ensure_column("使用栏目")
    col2, _ = column_service.ensure_column("空栏目")
    rd = _make("统计单", date(2026, 12, 22), colname="使用栏目")
    item = RundownItem.objects.create(rundown_id=rd.id, sortno=1, title="a")
    column_service.set_item_columns(item, ["使用栏目"], primary="使用栏目")
    doc = Doc.objects.create(
        title="分类稿", submitted_at=datetime(2026, 12, 22, 9, 0),
        status=0, ver=1, row_ver=1,
    )
    DocTag.objects.create(doc_id=doc.id, tag_id=col.tag_id)

    usage = column_service.column_usage()
    assert usage["使用栏目"]["items"] == 1
    assert usage["使用栏目"]["rundowns"] == 1
    assert usage["使用栏目"]["docs"] == 1

    page = editor_client.get("/templates/columns/").content.decode("utf-8")
    assert "使用栏目" in page and "1 份" in page and "1 条" in page and "1 篇稿件" in page

    # 删除有引用的栏目 → 转停用（保留主数据），页面标记已停用
    resp = editor_client.post("/templates/columns/", {
        "action": "col_delete", "id": str(col.id),
    })
    assert resp.status_code == 302
    col.refresh_from_db()
    assert col.enabled is False
    page2 = editor_client.get("/templates/columns/").content.decode("utf-8")
    assert "已停用" in page2
    # 停用后不再是「未使用栏目」候选（仅在已在用条目的回显里保留）
    from core.rd_common import _col_suggestions
    assert "使用栏目" not in _col_suggestions()

    # 空栏目（无引用）删除 → 物理删除
    resp2 = editor_client.post("/templates/columns/", {
        "action": "col_delete", "id": str(col2.id),
    })
    assert resp2.status_code == 302
    assert not RundownCol.objects.filter(name="空栏目").exists()

    # 重新启用
    editor_client.post("/templates/columns/", {
        "action": "col_enable", "id": str(col.id),
    })
    col.refresh_from_db()
    assert col.enabled is True


def test_doc_usage_records_and_doc_list_column_filter_and_batch_kind4(editor_client, db):
    """稿件页选用记录（多栏目/重播标记）；稿件库按栏目筛；批量可挂 kind=4 分类栏目。"""
    column_service.ensure_column("时政")
    column_service.ensure_column("头条")
    column_service.ensure_column("民生")
    rd = _make("选用单", date(2026, 12, 23), colname="时政")
    doc = Doc.objects.create(
        title="被选用稿件", submitted_at=datetime(2026, 12, 23, 9, 0),
        status=0, ver=1, row_ver=1,
    )
    other_doc = Doc.objects.create(
        title="其他稿件", submitted_at=datetime(2026, 12, 23, 9, 0),
        status=0, ver=1, row_ver=1,
    )
    item = RundownItem.objects.create(
        rundown_id=rd.id, sortno=1, item_type=0, doc_id=doc.id, title="被选用稿件",
    )
    column_service.set_item_columns(item, ["时政", "头条"], primary="时政")

    # 稿件页：选用记录含多个栏目与「再次选用」入口
    form_html = editor_client.get("/docs/%d/edit/" % doc.id).content.decode("utf-8")
    assert "节目单选用记录" in form_html and "共选用 1 次" in form_html
    assert "头条" in form_html and "再次选用" in form_html
    assert "rd_replay" not in form_html

    # 稿件库栏目筛选：按稿件分类栏目（Tag kind=4）
    classify_tag = Tag.objects.get(name="民生", kind=4)
    DocTag.objects.create(doc_id=doc.id, tag_id=classify_tag.id)
    filtered = editor_client.get("/docs/", {"col": "民生"}).content.decode("utf-8")
    assert "被选用稿件" in filtered and "其他稿件" not in filtered
    unfiltered = editor_client.get("/docs/", {"col": "时政"}).content.decode("utf-8")
    assert "被选用稿件" not in unfiltered

    # 批量挂接 kind=4 栏目分类（此前只允许 2/3）
    resp = editor_client.post("/docs/batch/tag/", {
        "ids": str(other_doc.id), "tagid": str(classify_tag.id), "next": "/docs/",
    })
    assert resp.status_code == 302
    assert DocTag.objects.filter(doc_id=other_doc.id, tag_id=classify_tag.id).exists()


def test_api_rundown_columns_and_policy_scope(db):
    """API：节目单返回 columns（默认 ∪ 条目栏目）；restricted 范围不因条目栏目失效/越权。"""
    import json

    from core.api.auth import create_token
    from core.api.policy import normalize_data_scope
    from core.models import ApiToken

    raw, _obj = create_token(
        "栏目接口", ["rundowns.read"], data_scope={
            "rundowns": {"mode": "restricted", "colnames": ["时政"]},
        },
    )
    column_service.ensure_column("时政")
    column_service.ensure_column("专题")
    inside = _make("含时政", date(2026, 12, 23), colname="专题")
    item = RundownItem.objects.create(rundown_id=inside.id, sortno=1, title="a")
    column_service.set_item_columns(item, ["时政"], primary="时政")
    outside = _make("不含时政", date(2026, 12, 22), colname="专题")

    client = Client(HTTP_HOST="localhost")
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer " + raw
    body = json.loads(client.get("/api/v1/rundowns").content.decode("utf-8"))
    ids = [row["id"] for row in body["data"]["items"]]
    assert ids == [inside.id], ids
    row = body["data"]["items"][0]
    assert set(row["columns"]) >= {"专题", "时政"}

    detail = json.loads(
        client.get("/api/v1/rundowns/%d" % inside.id).content.decode("utf-8")
    )
    assert set(detail["data"]["columns"]) >= {"专题", "时政"}
    assert detail["data"]["items"][0]["columns"] == ["时政"]
    denied = client.get("/api/v1/rundowns/%d" % outside.id)
    assert denied.status_code == 404
    assert normalize_data_scope({"rundowns": {"mode": "restricted", "colnames": ["时政"]}})
    assert ApiToken.objects.filter(name="栏目接口").exists()
