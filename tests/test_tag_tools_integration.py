"""标签归类增强集成测试：多目标/互斥、范围限制、清理重建与预筛。"""

from __future__ import annotations

from datetime import datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import doc_classify, rbac
from core.auth import populate_session
from core.models import Doc, DocTag, OAUser, Platform, Tag, TagRule

pytestmark = pytest.mark.integration


def _session_client(uid: int, group: str = "admin") -> Client:
    rbac.set_user_group(uid, group)
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


@pytest.fixture
def editor_client(db):
    user = OAUser.objects.create(username="__tagtools_editor__")
    return _session_client(user.id, "admin")


def _make_doc(title: str, content: str = "", *, doc_type: str = "standard",
              docdata: datetime | None = None) -> Doc:
    return Doc.objects.create(
        title=title,
        content=content,
        submitted_at=docdata or datetime.now(),
        platform_id=doc_type,
        status=1,
        ver=1,
        row_ver=1,
    )


def _tags_of(doc_id: int) -> set[int]:
    return set(DocTag.objects.filter(doc_id=doc_id).values_list("tag_id", flat=True))


def _save_rule(client, **payload):
    data = {
        "action": "rule_save",
        "keywords": "关键词",
        "min_keyword_hits": "1",
        "keyword_scope": "both",
        "keyword_mode": "any",
        "signal_mode": "all",
        "keep": "",
        "condition_mode": "all",
        "enabled": "1",
        "auto_fill": "1",
    }
    data.update(payload)
    return client.post(reverse("tag_rules"), data)


def test_tag_workspace_pages_follow_standard_layout(editor_client):
    Tag.objects.create(name="__layout_tag__", kind=3)
    for url_name in ("tags_list", "tag_rules", "tag_maint", "tag_cleanup"):
        response = editor_client.get(reverse(url_name))
        assert response.status_code == 200, url_name
    assert 'class="app-list"' in editor_client.get(reverse("tags_list")).content.decode("utf-8")
    rules_html = editor_client.get(reverse("tag_rules")).content.decode("utf-8")
    for section in ("归类目标", "关键词条件", "语义信号", "规则设置"):
        assert section in rules_html


def test_tag_page_forms_pilot(editor_client, client):
    """标签库单页试点：TagForm(ModelForm) 校验与保存行为不变。"""
    assert "err=name" in editor_client.post(
        reverse("tag_add"), {"name": "  "}
    )["Location"]
    assert "err=long" in editor_client.post(
        reverse("tag_add"), {"name": "x" * 51}
    )["Location"]

    created = editor_client.post(
        reverse("tag_add"),
        {"name": "__form_tag__", "kind": "2", "color": "#FCF3CF"},
    )
    assert created.status_code == 302 and "added=" in created["Location"]
    tag = Tag.objects.get(name="__form_tag__")
    assert (tag.kind, tag.color) == (2, "#FCF3CF")
    assert "err=dup" in editor_client.post(
        reverse("tag_add"), {"name": "__form_tag__"}
    )["Location"]

    invalid = editor_client.post(
        reverse("tag_save", args=[tag.id]),
        {"name": "", "kind": "3", "color": "#FCF3CF", "kw": "form"},
    )
    assert "err=name" in invalid["Location"] and "kw=form" in invalid["Location"]

    saved = editor_client.post(
        reverse("tag_save", args=[tag.id]),
        {"name": "__form_tag_2__", "kind": "3", "color": "bad", "kw": "form"},
    )
    assert saved.status_code == 302 and "kw=form" in saved["Location"]
    tag.refresh_from_db()
    assert (tag.name, tag.kind, tag.color) == ("__form_tag_2__", 3, "#E5ECF9")


def test_rule_multi_target_parallel_and_exclusive(editor_client):
    type_tag = Tag.objects.create(name="__mt_type__", kind=2)
    col_a = Tag.objects.create(name="__mt_col_a__", kind=3)
    col_b = Tag.objects.create(name="__mt_col_b__", kind=3)

    response = _save_rule(
        editor_client,
        platform_target="newmedia",
        type_target=str(type_tag.id),
        column_targets=[str(col_a.id)],
        keywords="组合",
        priority="10",
    )
    assert response.status_code == 302
    rule = TagRule.objects.order_by("-id").first()
    assert rule.platform_id == "newmedia"
    assert set(rule.target_tags.values_list("id", flat=True)) == {type_tag.id, col_a.id}
    html = editor_client.get(reverse("tag_rules") + "?edit=%d" % rule.id).content.decode("utf-8")
    assert 'value="newmedia" selected' in html
    assert 'value="%d" selected' % type_tag.id in html
    assert 'value="%d" selected' % col_a.id in html

    # 另一条规则只指定平台与其它标签；两条规则并行命中
    other = TagRule.objects.create(
        target_kind="platform", platform_id="standard", keywords="组合",
        priority=5, enabled=True, auto_fill=True,
    )
    other.target_tags.set([type_tag, col_b])
    sug = doc_classify.suggest_document("组合稿件", "", [rule, other])
    assert sug["platform"]["code"] == "newmedia"
    assert sug["type"]["tag_id"] == type_tag.id
    assert {item["tag_id"] for item in sug["columns"]} == {col_a.id, col_b.id}

    # 同一互斥分组只保留命中效果最好的一条（高优先级规则，未指定类型）
    rule.exclusive_group = "出口渠道"
    rule.save(update_fields=["exclusive_group"])
    other.exclusive_group = "出口渠道"
    other.save(update_fields=["exclusive_group"])
    sug = doc_classify.suggest_document("组合稿件", "", [rule, other])
    assert sug["platform"]["code"] == "newmedia"
    assert sug["type"]["tag_id"] == type_tag.id
    assert [item["tag_id"] for item in sug["columns"]] == [col_a.id]

    # 只指定平台目标的规则：标记平台但不强制写入类型标签
    response = _save_rule(
        editor_client,
        platform_target="newmedia",
        keywords="只标平台",
        priority="20",
    )
    assert response.status_code == 302
    save = editor_client.post(
        "/docs/save/0/",
        {
            "DocTitle": "只标平台稿",
            "EditorContent": "<p>正文</p>",
            "doctype": "",
            "status": "0",
        },
    )
    assert save.status_code in (200, 302)
    doc = Doc.objects.get(title="只标平台稿")
    assert doc.platform_id == "newmedia"
    assert _tags_of(doc.id) == set()


def test_scope_limit_and_date_for_rules_and_attach(editor_client):
    type_tag = Tag.objects.create(name="__scope_type__", kind=2)
    TagRule.objects.create(
        target_kind="tag", tag=type_tag, keywords="范围稿",
        keyword_scope="title", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True, priority=10,
    )
    docs = [
        _make_doc("__范围稿_一__", docdata=datetime(2026, 11, 1, 9, 0)),
        _make_doc("__范围稿_二__", docdata=datetime(2026, 11, 2, 9, 0)),
        _make_doc("__范围稿_三__", docdata=datetime(2026, 11, 3, 9, 0)),
    ]
    preview = editor_client.get(
        reverse("tag_rules"),
        {
            "action": "scan_preview",
            "apply_platform": "1",
            "apply_type": "1",
            "apply_columns": "1",
            "fill_type_only": "1",
            "limit": "2",
        },
    )
    assert preview.status_code == 200
    scan_preview = preview.context["scan_preview"]
    assert scan_preview["scanned_count"] == 2
    assert scan_preview["changed_count"] == 2

    applied = editor_client.post(
        reverse("tag_rules"),
        {
            "action": "scan_apply",
            "apply_platform": "1",
            "apply_type": "1",
            "apply_columns": "1",
            "fill_type_only": "1",
            "limit": "2",
        },
    )
    assert applied.status_code == 302
    assert _tags_of(docs[0].id) == set()
    assert _tags_of(docs[1].id) == {type_tag.id}
    assert _tags_of(docs[2].id) == {type_tag.id}

    # 日期范围：仅处理指定提交时间范围内的稿件
    old = _make_doc("__期限稿_旧__", docdata=datetime(2026, 10, 1, 9, 0))
    new = _make_doc("__期限稿_新__", docdata=datetime(2026, 11, 15, 9, 0))
    date_tag = Tag.objects.create(name="__scope_date_type__", kind=2)
    TagRule.objects.create(
        target_kind="tag", tag=date_tag, keywords="期限稿",
        keyword_scope="title", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True, priority=10,
    )
    dated = editor_client.get(
        reverse("tag_rules"),
        {
            "action": "scan_preview",
            "apply_type": "1",
            "fill_type_only": "1",
            "date_field": "DocData",
            "date_from": "2026-11-10",
            "date_to": "2026-11-30",
        },
    )
    assert dated.context["scan_preview"]["scanned_count"] == 1
    assert old.id not in {
        row["id"] for row in dated.context["scan_preview"]["sample"]
    }
    assert new is not None

    # 按专栏名自动挂接：由标签名派生关键词，支持仅按单个规则预览与补齐旧稿
    attach_docs = [
        _make_doc("__挂接范围稿_一__"),
        _make_doc("__挂接范围稿_二__"),
        _make_doc("__挂接范围稿_三__"),
    ]
    created = editor_client.post(reverse("tag_rules"), {
        "action": "column_rule_save",
        "new_name": "挂接范围稿",
        "new_color": "#FCF3CF",
        "mode": "any",
        "enabled": "1",
        "auto_fill": "1",
    })
    assert created.status_code == 302
    attach_tag = Tag.objects.get(name="挂接范围稿")
    assert attach_tag.kind == 3
    column_rule = TagRule.objects.get(
        source=TagRule.SOURCE_COLUMN_NAME, tag=attach_tag
    )
    assert column_rule.column_match_mode == "any"

    preview = editor_client.get(reverse("tag_rules"), {
        "action": "scan_preview",
        "only_rule": str(column_rule.id),
        "apply_columns": "1",
        "limit": "1",
    })
    assert preview.status_code == 200
    assert preview.context["scan_preview"]["scanned_count"] == 1
    assert preview.context["only_rule_id"] == column_rule.id

    applied = editor_client.post(reverse("tag_rules"), {
        "action": "scan_apply",
        "only_rule": str(column_rule.id),
        "apply_columns": "1",
        "limit": "1",
    })
    assert applied.status_code == 302
    assert _tags_of(attach_docs[0].id) == set()
    assert _tags_of(attach_docs[1].id) == set()
    assert _tags_of(attach_docs[2].id) == {attach_tag.id}


def test_column_rule_normalization_validation_and_cleanup_scope(editor_client):
    _make_doc("__范围表单稿_一__", docdata=datetime(2026, 11, 10, 8, 0))
    _make_doc("__范围表单稿_二__", docdata=datetime(2026, 11, 20, 8, 0))
    created = editor_client.post(reverse("tag_rules"), {
        "action": "column_rule_save",
        "new_name": "【范围表单稿】",
        "new_color": "#FCF3CF",
        "mode": "marker",
        "enabled": "1",
    })
    assert created.status_code == 302
    tag = Tag.objects.get(name="范围表单稿")
    assert tag.kind == 3
    rule = TagRule.objects.get(source=TagRule.SOURCE_COLUMN_NAME, tag=tag)
    assert rule.column_match_mode == "marker"

    Tag.objects.create(name="__scope_type__", kind=2)
    conflict = editor_client.post(reverse("tag_rules"), {
        "action": "column_rule_save",
        "new_name": "__scope_type__",
        "mode": "any",
        "enabled": "1",
    })
    assert conflict.status_code == 200
    assert "同名标签已存在且不是专栏标签" in conflict.content.decode("utf-8")

    # 同标签重复配置不会新增多条规则
    updated = editor_client.post(reverse("tag_rules"), {
        "action": "column_rule_save",
        "new_name": "范围表单稿",
        "mode": "any",
        "enabled": "1",
    })
    assert updated.status_code == 302
    assert TagRule.objects.filter(
        source=TagRule.SOURCE_COLUMN_NAME, tag=tag
    ).count() == 1
    rule.refresh_from_db()
    assert rule.column_match_mode == "any"

    empty = editor_client.post(
        reverse("tag_cleanup"),
        {"action": "cleanup_apply", "include_deleted": "on"},
    )
    assert empty.status_code == 200
    assert empty.context["msg"] == "请至少选择一项清理或重建操作。"
    assert empty.context["options"]["include_deleted"] is True
    assert empty.context["options"]["clear_type"] is False


def test_column_rule_derived_keywords_follow_rename_and_autofill(editor_client):
    col = Tag.objects.create(name="旧专栏", kind=3)
    saved = editor_client.post(reverse("tag_rules"), {
        "action": "column_rule_save",
        "tag_id": str(col.id),
        "mode": "marker",
        "enabled": "1",
        "auto_fill": "1",
    })
    assert saved.status_code == 302
    rule = TagRule.objects.select_related("tag").prefetch_related("target_tags").get(
        source=TagRule.SOURCE_COLUMN_NAME, tag=col
    )
    assert doc_classify.suggest_document("【旧专栏】稿件", "", [rule])["columns"][0]["tag_id"] == col.id
    assert doc_classify.suggest_document("普通稿件", "", [rule])["columns"] == []

    # 标签改名后匹配词自动跟随
    col.name = "新专栏"
    col.save(update_fields=["name"])
    rule = TagRule.objects.select_related("tag").prefetch_related("target_tags").get(
        pk=rule.pk
    )
    assert doc_classify.suggest_document("【新专栏】稿件", "", [rule])["columns"][0]["tag_id"] == col.id
    assert doc_classify.suggest_document("【旧专栏】稿件", "", [rule])["columns"] == []

    # 编辑页保存时按专栏名规则自动补齐专栏标签
    resp = editor_client.post("/docs/save/0/", {
        "DocTitle": "【新专栏】自动补齐测试",
        "EditorContent": "<p>正文</p>",
        "gjdata": "",
        "doctype": "standard",
        "doctypeTouched": "1",
    })
    assert resp.status_code in (200, 302)
    doc = Doc.objects.get(title="【新专栏】自动补齐测试")
    assert _tags_of(doc.id) == {col.id}

    # 手工规则列表与专栏名规则分区展示，删除专栏名规则不删除标签
    manual_tag = Tag.objects.create(name="__manual_col__", kind=3)
    _save_rule(
        editor_client,
        column_targets=[str(manual_tag.id)],
        keywords="手工",
    )
    page = editor_client.get(reverse("tag_rules"))
    assert page.status_code == 200
    assert len(page.context["rules"]) == 1
    assert len(page.context["column_rule_rows"]) == 1
    html = page.content.decode("utf-8")
    assert "按专栏名自动挂接" in html
    assert "查漏补缺" not in html

    deleted = editor_client.post(reverse("tag_rules"), {
        "action": "column_rule_delete", "rule_id": str(rule.id),
    })
    assert deleted.status_code == 302
    assert not TagRule.objects.filter(pk=rule.pk).exists()
    assert Tag.objects.filter(pk=col.id).exists()


def test_cleanup_repair_and_rebuild(editor_client):
    invalid = Tag.objects.create(name="__cleanup_invalid__", kind=1)
    type_keep = Tag.objects.create(name="__cleanup_type_keep__", kind=2)
    type_drop = Tag.objects.create(name="__cleanup_type_drop__", kind=2)
    col = Tag.objects.create(name="__cleanup_col__", kind=3)
    multi_doc = _make_doc("__cleanup_multi__")
    DocTag.objects.create(doc_id=multi_doc.id, tag_id=type_keep.id)
    DocTag.objects.create(doc_id=multi_doc.id, tag_id=type_drop.id)

    repair = editor_client.post(reverse("tag_kindfix"))
    assert repair.status_code == 302 and "/tags/cleanup/" in repair["Location"]
    invalid.refresh_from_db()
    assert invalid.kind == 3
    repair = editor_client.post(reverse("tag_typefix"))
    assert repair.status_code == 302 and "/tags/cleanup/" in repair["Location"]
    assert _tags_of(multi_doc.id) == {type_keep.id}

    good_type = Tag.objects.create(name="__cleanup_good_type__", kind=2)
    good_col = Tag.objects.create(name="__cleanup_good_col__", kind=3)
    rule = TagRule.objects.create(
        target_kind="platform", platform_id="newmedia", keywords="重建",
        keyword_scope="title", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True, priority=10,
    )
    rule.target_tags.set([good_type, good_col])
    old_doc = _make_doc("__清理_旧稿__", doc_type="newmedia")
    new_doc = _make_doc("__清理_重建稿__", doc_type="newmedia")
    DocTag.objects.create(doc_id=old_doc.id, tag_id=type_drop.id)
    DocTag.objects.create(doc_id=old_doc.id, tag_id=col.id)
    DocTag.objects.create(doc_id=new_doc.id, tag_id=type_drop.id)
    DocTag.objects.create(doc_id=new_doc.id, tag_id=col.id)

    page = editor_client.get(reverse("tag_cleanup"))
    assert page.status_code == 200
    assert "清理与重建" in page.content.decode("utf-8")

    preview = editor_client.get(
        reverse("tag_cleanup"),
        {
            "action": "cleanup_preview",
            "clear_type": "1",
            "clear_columns": "1",
            "reset_platform": "1",
            "rebuild": "1",
            "limit": "1",
        },
    )
    assert preview.status_code == 200
    assert preview.context["preview"]["docs"] == 1

    applied = editor_client.post(
        reverse("tag_cleanup"),
        {
            "action": "cleanup_apply",
            "clear_type": "1",
            "clear_columns": "1",
            "reset_platform": "1",
            "rebuild": "1",
        },
    )
    assert applied.status_code == 302
    assert "cleaned=1" in applied["Location"]
    old_doc.refresh_from_db()
    new_doc.refresh_from_db()
    assert old_doc.platform_id == "standard"
    assert _tags_of(old_doc.id) == set()
    assert new_doc.platform_id == "newmedia"
    assert _tags_of(new_doc.id) == {good_type.id, good_col.id}


def test_prefilter_matches_engine_without_false_negatives(db):
    type_tag = Tag.objects.create(name="__prefilter_type__", kind=2)
    a = _make_doc("__预筛_独特词A__")
    b = _make_doc("__预筛_普通B__")
    c = _make_doc("__预筛_普通C__", "<p>正文包含独特词</p>")
    rule = TagRule.objects.create(
        target_kind="tag", tag=type_tag, keywords="独特词",
        keyword_scope="both", keyword_mode="any", min_keyword_hits=1,
        enabled=True, auto_fill=True,
    )
    queryset = Doc.objects.filter(id__in=[a.id, b.id, c.id], deleted_at__isnull=True)
    filtered_ids = set(
        doc_classify.prefilter_queryset(queryset, [rule]).values_list("id", flat=True)
    )
    assert filtered_ids == {a.id, c.id}
    assert doc_classify.suggest_document("预筛 独特词", "", [rule])["type"]["tag_id"] == type_tag.id
    assert doc_classify.suggest_document("预筛 普通", "<p>独特词</p>", [rule])["type"]["tag_id"] == type_tag.id
    assert doc_classify.suggest_document("预筛 普通", "<p>正文</p>", [rule])["type"] is None

    # 语义与关键词任一满足时，预筛必须退回全量，避免漏掉仅由语义命中的稿件
    any_rule = TagRule(
        id=999, target_kind="tag", tag=type_tag, keywords="独特词",
        min_sync=1, condition_mode="any", enabled=True,
    )
    all_ids = set(
        doc_classify.prefilter_queryset(queryset, [any_rule]).values_list("id", flat=True)
    )
    assert all_ids == {a.id, b.id, c.id}
    all_rule = TagRule(
        id=998, target_kind="tag", tag=type_tag, keywords="独特词",
        min_sync=1, condition_mode="all", enabled=True,
    )
    all_filtered = set(
        doc_classify.prefilter_queryset(queryset, [all_rule]).values_list("id", flat=True)
    )
    assert all_filtered == {a.id, c.id}

    scan = doc_classify.scan_docs_for_rules(queryset, [rule], limit=10)
    assert scan["scanned_count"] == 2
    assert scan["changed_count"] == 2
    assert [row["id"] for row in scan["sample"]] == [c.id, a.id] or {
        row["id"] for row in scan["sample"]
    } == {a.id, c.id}
