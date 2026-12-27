# -*- coding: utf-8 -*-
"""栏目信息架构（整单单栏目修正）：整单唯一栏目、重播溯源、筛选/统计/API 与稿件分类栏目。"""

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
    Doc, DocTag, FormType, OAUser, Rundown, RundownCol, RundownItem, Tag,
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
    col = column_service.get_or_create_column(colname) if colname else None
    return Rundown.objects.create(
        rdate=rdate,
        title=title,
        colname=col.name if col else "",
        column=col,
        create_time=datetime(2026, 12, 20, 8, 0),
        creator_name="张三",
    )


def _row_payload(item: RundownItem, **overrides) -> dict:
    payload = {
        "rn_%d_title" % item.id: item.title or "",
        "rn_%d_rep" % item.id: item.reporter or "",
        "rn_%d_dur" % item.id: item.duration or "",
        "rn_%d_src" % item.id: item.source or "",
        "rn_%d_rem" % item.id: item.remark or "",
    }
    payload.update(overrides)
    return payload


def test_rundown_single_column_save_and_apply(editor_client, db):
    """整单只有一个栏目：编排页无条目级栏目控件；保存/应用后全部条目共用。"""
    column_service.ensure_column("时政")
    column_service.ensure_column("专题")
    rd = _make("单栏目单", date(2026, 12, 21), colname="时政")
    item1 = RundownItem.objects.create(rundown_id=rd.id, sortno=1, title="条目一")
    item2 = RundownItem.objects.create(rundown_id=rd.id, sortno=2, title="条目二")

    page = editor_client.get("/rundown/%d/edit/" % rd.id).content.decode("utf-8")
    assert "栏目 时政" in page
    assert 'id="rdMetaCol"' in page and page.count('id="rdMetaCol"') == 1
    assert 'rn_%d_col' % item1.id not in page
    assert 'rn_%d_addcol' % item1.id not in page
    assert "附加栏目" not in page and "批量设栏目" not in page
    assert "rd-group-head" not in page and "分组视图" not in page
    assert "应用到全部条目" not in page and "默认栏目" not in page

    resp = editor_client.post(
        "/rundown/%d/items/save/" % rd.id,
        {
            "rd_version": str(rd.version),
            "rowOrder": "%d,%d" % (item1.id, item2.id),
            "md_title": "单栏目单",
            "md_colname": "专题",
            **_row_payload(item1, **{"rn_%d_title" % item1.id: "条目一改"}),
            **_row_payload(item2),
        },
    )
    assert resp.status_code == 302 and "msg=saved" in resp["Location"]
    rd.refresh_from_db()
    item1.refresh_from_db()
    item2.refresh_from_db()
    assert rd.column_id and rd.column.name == "专题" and rd.colname == "专题"
    assert item1.colname == "专题" and item2.colname == "专题"
    assert item1.title == "条目一改"

    # 旧脚本/快捷动作：设置整单栏目同样同步全部条目
    applied = editor_client.post(
        "/rundown/%d/apply-col/" % rd.id,
        {"rd_version": str(rd.version), "colname": "时政"},
    )
    assert applied.status_code == 302
    rd.refresh_from_db()
    item1.refresh_from_db()
    item2.refresh_from_db()
    assert rd.column.name == "时政"
    assert item1.colname == "时政" and item2.colname == "时政"


def test_projection_uses_sheet_column_not_item_or_doc_classification(editor_client, db):
    """打印前缀/投影使用节目单栏目；忽略条目残留字符串与稿件分类栏目。"""
    from core.rd_common import _item_rows
    from core.rd_projection import build_items

    from core import rundown_rules

    rundown_rules.save_rules({"title_prefix": "{type}{col}"})
    column_service.ensure_column("播出栏目")
    column_service.ensure_column("分类栏目")
    type_tag = Tag.objects.create(name="__col_type__", kind=2)
    classify_tag = Tag.objects.get(name="分类栏目", kind=4)
    doc = Doc.objects.create(
        title="栏目前缀测试", submitted_at=datetime(2026, 12, 21, 9, 0),
        platform_id="standard", status=0, ver=1, row_ver=1,
    )
    DocTag.objects.create(doc_id=doc.id, tag_id=type_tag.id)
    DocTag.objects.create(doc_id=doc.id, tag_id=classify_tag.id)
    rd = _make("前缀单", date(2026, 12, 21), colname="播出栏目")
    RundownItem.objects.create(
        rundown_id=rd.id, sortno=1, item_type=0, doc_id=doc.id,
        colname="旧条目栏目", title="栏目前缀测试",
    )

    rows = _item_rows(rd)
    assert rows[0]["colname"] == "播出栏目"
    items = build_items(rd, rows=rows)
    assert items[0]["{i_colname}"] == "播出栏目"
    assert items[0]["{i_columns}"] == "播出栏目"
    assert items[0]["{i_title}"] == "【__col_type__】【播出栏目】栏目前缀测试"
    assert "分类栏目" not in items[0]["{i_title}"]
    assert "旧条目栏目" not in items[0]["{i_title}"]


def test_rundown_list_filter_by_sheet_column(editor_client, db):
    """节目单列表/选项按整单栏目筛选，含旧 colname 镜像兜底；不再展示 +N。"""
    column_service.ensure_column("专题")
    column_service.ensure_column("时政")
    _make("时政单", date(2026, 12, 22), colname="时政")
    _make("专题单", date(2026, 12, 21), colname="专题")
    legacy = Rundown.objects.create(
        rdate=date(2026, 12, 20), title="旧镜像单", colname="时政",
        create_time=datetime(2026, 12, 20, 8, 0), creator_name="张三",
    )

    html = editor_client.get("/rundown/", {"col": "时政"}).content.decode("utf-8")
    assert "时政单" in html and legacy.title in html and "专题单" not in html
    listing = editor_client.get("/rundown/").content.decode("utf-8")
    assert "时政" in listing and "专题" in listing
    assert "附加栏目" not in listing and "+1" not in listing

    options = editor_client.get("/rundown/options/", {"col": "专题"}).json()
    assert [item["title"] for item in options["items"]] == ["专题单"]


def test_replay_uses_target_sheet_column_and_docs_usage(editor_client, db):
    """重播在目标节目单新建条目并归入目标单栏目；稿件页选用记录显示单栏目。"""
    column_service.ensure_column("时政")
    column_service.ensure_column("晚间新闻")
    src_rd = _make("来源单", date(2026, 12, 21), colname="时政")
    dst_rd = _make("目标单", date(2026, 12, 22), colname="晚间新闻")
    doc = Doc.objects.create(
        title="重播条目", submitted_at=datetime(2026, 12, 21, 9, 0),
        status=0, ver=1, row_ver=1,
    )
    src_item = RundownItem.objects.create(
        rundown_id=src_rd.id, sortno=1, item_type=0, doc_id=doc.id,
        title="重播条目", reporter="李四", duration="2:00",
        source="自采", remark="首播", colname="时政",
    )

    resp = editor_client.post(
        "/rundown/%d/items/%d/replay/" % (src_rd.id, src_item.id),
        {"target_rd": str(dst_rd.id), "colname": "时政"},
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
    )
    assert resp.status_code == 200 and resp.json()["ok"]
    new_item = RundownItem.objects.get(pk=resp.json()["item_id"])
    assert new_item.rundown_id == dst_rd.id
    assert new_item.replay_of_id == src_item.id
    assert new_item.title == "重播条目" and new_item.reporter == "李四"
    # 忽略客户端指定栏目，沿用目标节目单唯一栏目
    assert new_item.colname == "晚间新闻"
    src_item.refresh_from_db()
    assert src_item.colname == "时政"

    # 稿件编辑页选用记录：按节目单展示单栏目与重播标记，无目标栏目选择器
    form_html = editor_client.get("/docs/%d/edit/" % doc.id).content.decode("utf-8")
    assert "节目单选用记录" in form_html and "共选用 2 次" in form_html
    assert "来源单" in form_html and "目标单" in form_html
    assert "晚间新闻" in form_html and "重播" in form_html
    assert "docReplayCol" not in form_html and "目标栏目（留空" not in form_html

    # 编排页重播表单为整页提交：非 AJAX 应跳转到目标节目单并带提示
    form_post = editor_client.post(
        "/rundown/%d/items/%d/replay/" % (src_rd.id, src_item.id),
        {"target_rd": str(dst_rd.id), "next": "/rundown/"},
    )
    assert form_post.status_code == 302
    assert "/rundown/%d/edit/" % dst_rd.id in form_post["Location"]
    assert "msg=replayed" in form_post["Location"]

    # 目标锁定 → 423
    dst_rd.locked = True
    dst_rd.save(update_fields=["locked"])
    denied = editor_client.post(
        "/rundown/%d/items/%d/replay/" % (src_rd.id, src_item.id),
        {"target_rd": str(dst_rd.id)},
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
    )
    assert denied.status_code == 423


def test_column_dictionary_usage_and_disable(editor_client, db):
    """栏目管理：使用数按节目单/稿件分类统计；有引用删除转停用，可再启用。"""
    col, _ = column_service.ensure_column("使用栏目")
    col2, _ = column_service.ensure_column("空栏目")
    _make("统计单", date(2026, 12, 22), colname="使用栏目")
    doc = Doc.objects.create(
        title="分类稿", submitted_at=datetime(2026, 12, 22, 9, 0),
        status=0, ver=1, row_ver=1,
    )
    DocTag.objects.create(doc_id=doc.id, tag_id=col.tag_id)

    usage = column_service.column_usage()
    assert usage["使用栏目"] == {"rundowns": 1, "docs": 1}

    page = editor_client.get("/columns/").content.decode("utf-8")
    assert "栏目管理" in page and "使用栏目" in page and "1 份" in page and "1 篇稿件" in page
    assert "默认打印样式" not in page, "日常栏目管理不应混入打印样式绑定"
    assert "使用条目" not in page and "1 条" not in page

    # 删除有引用的栏目 → 转停用（保留主数据），页面标记已停用
    resp = editor_client.post("/columns/", {
        "action": "col_delete", "id": str(col.id),
    })
    assert resp.status_code == 302
    col.refresh_from_db()
    assert col.enabled is False
    page2 = editor_client.get("/columns/").content.decode("utf-8")
    assert "已停用" in page2
    from core.rd_common import _col_suggestions
    assert "使用栏目" not in _col_suggestions()

    # 空栏目（无引用）删除 → 物理删除
    resp2 = editor_client.post("/columns/", {
        "action": "col_delete", "id": str(col2.id),
    })
    assert resp2.status_code == 302
    assert not RundownCol.objects.filter(name="空栏目").exists()

    # 重新启用
    editor_client.post("/columns/", {
        "action": "col_enable", "id": str(col.id),
    })
    col.refresh_from_db()
    assert col.enabled is True


def test_doc_list_column_filter_and_batch_kind4(editor_client, db):
    """稿件库按稿件分类栏目（Tag kind=4）筛选；批量挂接允许 kind=4。"""
    column_service.ensure_column("民生")
    doc = Doc.objects.create(
        title="民生稿件", submitted_at=datetime(2026, 12, 23, 9, 0),
        status=0, ver=1, row_ver=1,
    )
    other_doc = Doc.objects.create(
        title="其他稿件", submitted_at=datetime(2026, 12, 23, 9, 0),
        status=0, ver=1, row_ver=1,
    )
    classify_tag = Tag.objects.get(name="民生", kind=4)
    DocTag.objects.create(doc_id=doc.id, tag_id=classify_tag.id)

    filtered = editor_client.get("/docs/", {"col": "民生"}).content.decode("utf-8")
    assert "民生稿件" in filtered and "其他稿件" not in filtered
    unfiltered = editor_client.get("/docs/", {"col": "时政"}).content.decode("utf-8")
    assert "民生稿件" not in unfiltered

    resp = editor_client.post("/docs/batch/tag/", {
        "ids": str(other_doc.id), "tagid": str(classify_tag.id), "next": "/docs/",
    })
    assert resp.status_code == 302
    assert DocTag.objects.filter(doc_id=other_doc.id, tag_id=classify_tag.id).exists()


def test_api_rundown_columns_and_policy_scope(db):
    """API：节目单只返回整单栏目（列表与条目均为单元素）；范围策略按整单栏目过滤。"""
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
    inside = _make("含时政", date(2026, 12, 23), colname="时政")
    RundownItem.objects.create(rundown_id=inside.id, sortno=1, title="a")
    outside = _make("不含时政", date(2026, 12, 22), colname="专题")

    client = Client(HTTP_HOST="localhost")
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer " + raw
    body = json.loads(client.get("/api/v1/rundowns").content.decode("utf-8"))
    ids = [row["id"] for row in body["data"]["items"]]
    assert ids == [inside.id], ids
    row = body["data"]["items"][0]
    assert row["colname"] == "时政" and row["columns"] == ["时政"]

    detail = json.loads(
        client.get("/api/v1/rundowns/%d" % inside.id).content.decode("utf-8")
    )
    assert detail["data"]["colname"] == "时政"
    assert detail["data"]["columns"] == ["时政"]
    assert detail["data"]["items"][0]["colname"] == "时政"
    assert detail["data"]["items"][0]["columns"] == ["时政"]
    denied = client.get("/api/v1/rundowns/%d" % outside.id)
    assert denied.status_code == 404
    assert normalize_data_scope({"rundowns": {"mode": "restricted", "colnames": ["时政"]}})
    assert ApiToken.objects.filter(name="栏目接口").exists()
