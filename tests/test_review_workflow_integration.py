"""稿件审核工作流集成测试（独立 PG 测试库）。

覆盖：
- 默认单审流程：通过/不通过/意见公开/重新提交轮次/旧入口兼容/保存不改状态；
- 平台多阶段流程与身份组限定、默认流程兜底；
- 审后改稿 stale 提醒与复审清除；
- 审核流程配置页增删改与删除保护、身份组引用保护。

    pytest -m integration tests/test_review_workflow_integration.py
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac, review as review_service
from core.auth import populate_session
from core.models import (
    Doc, DocReview, DocReviewEdit, DocRevision, OAUser, ReviewFlow, ReviewPreset,
    ReviewStage,
)

pytestmark = pytest.mark.integration


def _session_client(uid: int, group: str) -> Client:
    rbac.set_user_group(uid, group)
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _user_client(username: str, group: str):
    user = OAUser.objects.create(username=username)
    return user, _session_client(user.id, group)


def _save_doc(client: Client, title: str, *, platform: str = "standard",
              content: str = "<p>初稿正文</p>", **extra) -> Doc:
    payload = {
        "DocTitle": title,
        "EditorContent": content,
        "gjdata": "",
        "doctype": platform,
        "doctypeTouched": "1",
        "status": "0",
    }
    payload.update(extra)
    response = client.post("/docs/save/0/", payload)
    assert response.status_code in (200, 302), response.status_code
    doc = Doc.objects.filter(title=title).order_by("-id").first()
    assert doc is not None, "稿件未落库"
    return doc


def _redirect_params(response) -> dict:
    location = response.get("Location", "")
    return parse_qs(urlsplit(location).query)


def test_default_single_stage_review_flow_and_stale_cycle(db):
    reporter, rep_client = _user_client("__rw_reporter__", "reporter")
    _editor, editor_client = _user_client("__rw_editor__", "editor")

    default_flow = ReviewFlow.objects.get(is_default=True)
    stage = default_flow.stages.get()
    assert stage.key == "editor_review" and stage.sortno == 1

    doc = _save_doc(rep_client, "单审流程测试稿")
    assert int(doc.status) == 0
    assert doc.review_flow_id == default_flow.id
    assert int(doc.review_stage) == 1
    assert int(doc.review_round) == 1
    assert doc.review_approved_ver == 0

    state = review_service.basic_state(doc)
    assert state["status_text"] == "未审"

    # 不通过必须填写意见
    bad = editor_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "reject", "comment": "  ", "next": f"/docs/{doc.id}/edit/"},
    )
    assert bad.status_code == 302
    assert _redirect_params(bad).get("review_err") == ["comment"]
    doc.refresh_from_db()
    assert int(doc.status) == 0

    rejected = editor_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "reject", "comment": "请补充信息来源", "next": f"/docs/{doc.id}/edit/"},
    )
    assert rejected.status_code == 302
    assert _redirect_params(rejected).get("review_ok") == ["reject"]
    doc.refresh_from_db()
    assert int(doc.status) == 2
    assert int(doc.review_stage) == 0
    rejection = DocReview.objects.filter(doc_id=doc.id, decision="reject").latest("id")
    assert rejection.comment == "请补充信息来源"
    assert rejection.stage_name == "编辑审核"
    assert rejection.reviewer_name == "__rw_editor__"

    # 审核意见对记者公开可见
    edit_html = rep_client.get(reverse("docs_edit", args=[doc.id])).content.decode("utf-8")
    assert "审核意见" in edit_html
    assert "请补充信息来源" in edit_html

    # 列表状态筛选能按聚合状态过滤
    rejected_list = rep_client.get(reverse("docs_list") + "?status=2").content.decode("utf-8")
    assert "单审流程测试稿" in rejected_list
    # 最新审核意见在列表提供按需查看入口（不占行内空间）
    assert "data-review-note-open" in rejected_list
    assert "请补充信息来源" in rejected_list
    pending_list = rep_client.get(reverse("docs_list") + "?status=0").content.decode("utf-8")
    assert "单审流程测试稿" not in pending_list

    # 未通过后记者修改并重新提交：轮次 +1、回到第一阶段
    resubmit = rep_client.post(
        reverse("docs_review_resubmit", args=[doc.id]),
        {"next": f"/docs/{doc.id}/edit/"},
    )
    assert resubmit.status_code == 302
    assert _redirect_params(resubmit).get("review_ok") == ["resubmit"]
    doc.refresh_from_db()
    assert int(doc.status) == 0
    assert int(doc.review_round) == 2
    assert int(doc.review_stage) == 1
    assert DocReview.objects.filter(
        doc_id=doc.id, round=2, decision="resubmit"
    ).exists()

    approved = editor_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "approve", "comment": "可发", "next": f"/docs/{doc.id}/edit/"},
    )
    assert approved.status_code == 302
    assert _redirect_params(approved).get("review_ok") == ["approve"]
    doc.refresh_from_db()
    assert int(doc.status) == 1
    assert int(doc.review_stage) == 0
    assert int(doc.review_approved_ver) == int(doc.ver)
    assert not review_service.basic_state(doc)["stale"]

    # 通过意见同样对记者公开可见
    approved_html = rep_client.get(reverse("docs_edit", args=[doc.id])).content.decode("utf-8")
    assert "可发" in approved_html

    # 终审通过后修改正文：保持 status=1，但页面醒目提示审后改稿
    before_ver = int(doc.ver)
    saved = editor_client.post(
        f"/docs/save/{doc.id}/",
        {
            "DocTitle": doc.title,
            "EditorContent": "<p>通过后修改的正文</p>",
            "gjdata": "",
            "doctype": doc.platform_id,
            "doctypeTouched": "1",
            "status": "2",  # 旧表单状态字段应被忽略
            "baseVer": str(before_ver),
            "rowVer": str(int(doc.row_ver)),
            "RevDiff": "",
        },
    )
    assert saved.status_code == 302
    doc.refresh_from_db()
    assert int(doc.status) == 1, "保存稿件不应修改审核状态"
    assert int(doc.ver) == before_ver + 1
    assert int(doc.review_approved_ver) == before_ver
    assert review_service.basic_state(doc)["stale"] is True
    stale_html = editor_client.get(reverse("docs_edit", args=[doc.id])).content.decode("utf-8")
    assert "审后已改稿" in stale_html
    list_html = editor_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "审后已改稿" in list_html

    # 复审通过：确认新版正文并清除提醒
    reconfirm = editor_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "approve", "comment": "已复核修改", "next": f"/docs/{doc.id}/edit/"},
    )
    assert reconfirm.status_code == 302
    assert _redirect_params(reconfirm).get("review_ok") == ["approve"]
    doc.refresh_from_db()
    assert int(doc.status) == 1
    assert int(doc.review_approved_ver) == int(doc.ver)
    assert review_service.basic_state(doc)["stale"] is False
    list_html = editor_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "审后已改稿" not in list_html


def test_multi_stage_flow_stage_groups_and_fallback(db):
    _admin, admin_client = _user_client("__rw_admin__", "admin")
    reporter, rep_client = _user_client("__rw_rep2__", "reporter")
    _editor, editor_client = _user_client("__rw_editor2__", "editor")

    rbac.save_group("senior_review", "终审编辑", {"docs.view", "docs.review"})
    rbac.bust_cache()
    senior, senior_client = _user_client("__rw_senior__", "senior_review")

    created = admin_client.post(reverse("review_flows"), {
        "action": "create_flow",
        "name": "标准平台多审流程",
        "enabled": "1",
        "platforms": ["standard"],
    })
    assert created.status_code == 302
    flow = ReviewFlow.objects.get(name="标准平台多审流程")
    assert not flow.is_default and flow.enabled
    platform_flow = __import__("core.models", fromlist=["Platform"]).Platform.objects.get(
        pk="standard")
    assert platform_flow.review_flow_id == flow.id

    stage1_resp = admin_client.post(reverse("review_flows"), {
        "action": "create_stage", "flow_id": str(flow.id),
        "key": "first_review", "name": "一审", "sortno": "1",
        "enabled": "1", "groups": ["editor"],
    })
    assert stage1_resp.status_code == 302
    stage2_resp = admin_client.post(reverse("review_flows"), {
        "action": "create_stage", "flow_id": str(flow.id),
        "key": "final_review", "name": "终审", "sortno": "2",
        "enabled": "1", "groups": ["senior_review"],
    })
    assert stage2_resp.status_code == 302
    assert flow.stages.count() == 2

    doc = _save_doc(rep_client, "多审流程测试稿")
    assert doc.review_flow_id == flow.id
    assert int(doc.review_stage) == 1
    assert review_service.basic_state(doc)["status_text"] == "待一审"

    # 终审组不能处理一审，编辑不能越级处理终审
    wrong_first = senior_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "approve", "comment": ""},
    )
    assert _redirect_params(wrong_first).get("review_err") == ["stage_perm"]
    doc.refresh_from_db()
    assert int(doc.review_stage) == 1

    first_ok = editor_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "approve", "comment": "一审通过"},
    )
    assert _redirect_params(first_ok).get("review_ok") == ["approve"]
    doc.refresh_from_db()
    assert int(doc.status) == 0
    assert int(doc.review_stage) == 2
    assert review_service.basic_state(doc)["status_text"] == "待终审"

    wrong_final = editor_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "approve", "comment": ""},
    )
    assert _redirect_params(wrong_final).get("review_err") == ["stage_perm"]
    doc.refresh_from_db()
    assert int(doc.review_stage) == 2

    final_ok = senior_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "approve", "comment": "终审通过"},
    )
    assert _redirect_params(final_ok).get("review_ok") == ["approve"]
    doc.refresh_from_db()
    assert int(doc.status) == 1
    assert int(doc.review_stage) == 0
    assert int(doc.review_approved_ver) == int(doc.ver)
    assert DocReview.objects.filter(doc_id=doc.id, decision="approve").count() == 2

    # 多阶段步骤条在编辑页可见
    html = rep_client.get(reverse("docs_edit", args=[doc.id])).content.decode("utf-8")
    assert "一审" in html and "终审" in html
    assert "最终审核" not in html

    # 绑定到不可用流程（停用/无阶段）的平台回退默认流程
    disabled = admin_client.post(reverse("review_flows"), {
        "action": "create_flow",
        "name": "停用流程",
        "platforms": ["newmedia"],
    })
    assert disabled.status_code == 302
    disabled_flow = ReviewFlow.objects.get(name="停用流程")
    fallback_doc = _save_doc(rep_client, "平台兜底测试稿", platform="newmedia")
    assert fallback_doc.review_flow_id == ReviewFlow.objects.get(is_default=True).id
    assert not disabled_flow.enabled


def test_review_config_page_crud_and_delete_protections(db):
    _admin, admin_client = _user_client("__rw_cfg_admin__", "admin")
    _editor, editor_client = _user_client("__rw_cfg_editor__", "editor")

    assert admin_client.get(reverse("review_flows")).status_code == 200
    assert editor_client.get(reverse("review_flows")).status_code == 403

    page_html = admin_client.get(reverse("review_flows")).content.decode("utf-8")
    assert "默认审核流程" in page_html and "编辑审核" in page_html

    # 默认流程不能删除
    default_flow = ReviewFlow.objects.get(is_default=True)
    blocked_default = admin_client.post(reverse("review_flows"), {
        "action": "delete_flow", "flow_id": str(default_flow.id),
    })
    assert blocked_default.status_code == 200
    assert "默认流程不能删除" in blocked_default.content.decode("utf-8")

    rbac.save_group("stage_group", "阶段组", {"docs.view", "docs.review"})
    rbac.bust_cache()

    created = admin_client.post(reverse("review_flows"), {
        "action": "create_flow", "name": "配置测试流程", "enabled": "1",
    })
    assert created.status_code == 302
    flow = ReviewFlow.objects.get(name="配置测试流程")

    add_stage = admin_client.post(reverse("review_flows"), {
        "action": "create_stage", "flow_id": str(flow.id),
        "key": "only_stage", "name": "唯一阶段", "sortno": "1",
        "enabled": "1", "groups": ["stage_group"],
    })
    assert add_stage.status_code == 302
    stage = ReviewStage.objects.get(flow=flow, key="only_stage")
    assert [g.name for g in stage.groups.all()] == ["stage_group"]

    # 重复标识/序号被拒
    dup = admin_client.post(reverse("review_flows"), {
        "action": "create_stage", "flow_id": str(flow.id),
        "key": "only_stage", "name": "重复", "sortno": "2", "enabled": "1",
    })
    assert dup.status_code == 200
    assert "相同阶段标识" in dup.content.decode("utf-8")

    # 最后一个阶段不能删除
    last_stage = admin_client.post(reverse("review_flows"), {
        "action": "delete_stage", "stage_id": str(stage.id),
    })
    assert last_stage.status_code == 200
    assert "至少保留一个阶段" in last_stage.content.decode("utf-8")
    assert ReviewStage.objects.filter(pk=stage.pk).exists()

    # 身份组被阶段绑定时不能删除
    group_blocked = admin_client.post(reverse("roles_page"), {
        "action": "delete_group", "key": "stage_group",
    })
    assert group_blocked.status_code == 200
    assert "已被审核流程阶段" in group_blocked.content.decode("utf-8")
    assert rbac.group_spec("stage_group", force=True) is not None

    # 增加第二阶段后，仍有在途稿件处于第一阶段时不能删除该阶段
    second_stage = admin_client.post(reverse("review_flows"), {
        "action": "create_stage", "flow_id": str(flow.id),
        "key": "second_stage", "name": "第二阶段", "sortno": "2",
        "enabled": "1",
    })
    assert second_stage.status_code == 302
    assert flow.stages.count() == 2
    reporter = OAUser.objects.create(username="__rw_cfg_rep__")
    doc = Doc.objects.create(
        title="在途阻塞测试稿", reporter=reporter, platform_id="standard",
        status=0, ver=1, submitted_at=datetime.now(),
        review_flow=flow, review_stage=1, review_round=1,
    )
    in_flight = admin_client.post(reverse("review_flows"), {
        "action": "delete_stage", "stage_id": str(stage.id),
    })
    assert in_flight.status_code == 200
    assert "仍有在途稿件处于该阶段" in in_flight.content.decode("utf-8")

    # 解除身份组绑定后可删身份组；有稿件引用时流程不能删除
    saved = admin_client.post(reverse("review_flows"), {
        "action": "update_stage", "stage_id": str(stage.id),
        "key": "only_stage", "name": "唯一阶段", "sortno": "1", "enabled": "1",
    })
    assert saved.status_code == 302
    assert stage.groups.count() == 0
    deleted_group = admin_client.post(reverse("roles_page"), {
        "action": "delete_group", "key": "stage_group",
    })
    assert deleted_group.status_code == 302 and "msg=deleted" in deleted_group["Location"]

    flow_blocked = admin_client.post(reverse("review_flows"), {
        "action": "delete_flow", "flow_id": str(flow.id),
    })
    assert flow_blocked.status_code == 200
    assert "仍有稿件在使用" in flow_blocked.content.decode("utf-8")

    # 清理引用后可以删除流程
    Doc.objects.filter(pk=doc.pk).update(review_flow=None)
    deleted_flow = admin_client.post(reverse("review_flows"), {
        "action": "delete_flow", "flow_id": str(flow.id),
    })
    assert deleted_flow.status_code == 302
    assert not ReviewFlow.objects.filter(pk=flow.id).exists()


def test_list_menu_trigger_and_status_correction(db):
    _reporter, rep_client = _user_client("__rw_corr_rep__", "reporter")
    _editor, editor_client = _user_client("__rw_corr_editor__", "editor")

    doc = _save_doc(rep_client, "状态更正测试稿")

    # 列表审稿列保留直出通过/不通过按钮，显示信息收敛到稿件列
    list_html = editor_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "doc-review-trigger" not in list_html
    assert "doc-review-actions" in list_html
    assert reverse("docs_review_action", args=[doc.id]) in list_html
    assert "不通过" in list_html
    assert "doc-list-chips" in list_html
    assert "doc-list-facts" in list_html
    assert "doc-list-meta" in list_html
    assert "app-table--compact" in list_html
    # 移动端切换为 BS6 堆叠卡片视图，并带常用意见快捷项
    assert "md:table-stacked" in list_html
    assert 'data-cell="审稿"' in list_html
    assert "请补充信息来源并核实" in list_html

    edit_html = editor_client.get(reverse("docs_edit", args=[doc.id])).content.decode("utf-8")
    assert 'data-bs-target="#docSummaryModal"' in edit_html
    assert "审核与记录" in edit_html
    assert 'class="doc-match-status" id="classifyBox"' in edit_html
    assert 'id="classifyHint"' in edit_html
    assert "分类与署名" in edit_html
    assert "属性与标签" not in edit_html
    assert "稿件属性" not in edit_html
    assert "更正状态" in edit_html
    assert "reviewCorrectModal" in edit_html
    assert "请补充信息来源并核实" in edit_html

    # 无审稿权限不能更正
    denied = rep_client.post(reverse("docs_review_correct", args=[doc.id]), {
        "target_status": "1", "comment": "越权",
    })
    assert denied.status_code == 302 and "denied=review" in denied["Location"]

    # 更正必须填写原因
    missing = editor_client.post(reverse("docs_review_correct", args=[doc.id]), {
        "target_status": "1", "comment": "", "next": f"/docs/{doc.id}/edit/",
    })
    assert _redirect_params(missing).get("review_err") == ["correct_comment"]
    doc.refresh_from_db()
    assert int(doc.status) == 0

    # 误操作：从待审更正为已通过
    fixed = editor_client.post(reverse("docs_review_correct", args=[doc.id]), {
        "target_status": "1", "comment": "误点通过更正", "next": f"/docs/{doc.id}/edit/",
    })
    assert fixed.status_code == 302
    assert _redirect_params(fixed).get("review_ok") == ["correct"]
    doc.refresh_from_db()
    assert int(doc.status) == 1
    assert int(doc.review_stage) == 0
    assert int(doc.review_round) == 2
    assert int(doc.review_approved_ver) == int(doc.ver)
    record = DocReview.objects.filter(doc_id=doc.id, decision="correct").latest("id")
    assert "误点通过更正" in record.comment
    assert "状态更正" in record.comment
    assert "已通过" in record.comment

    # 作者在编辑页可看到更正记录与原因
    rep_html = rep_client.get(reverse("docs_edit", args=[doc.id])).content.decode("utf-8")
    assert "状态更正" in rep_html
    assert "误点通过更正" in rep_html

    # 通过后改稿 -> stale；同状态更正为已通过可确认新版正文并清除提醒
    saved = editor_client.post(f"/docs/save/{doc.id}/", {
        "DocTitle": doc.title,
        "EditorContent": "<p>通过后再次修改</p>",
        "gjdata": "",
        "doctype": doc.platform_id,
        "doctypeTouched": "1",
        "baseVer": str(int(doc.ver)),
        "rowVer": str(int(doc.row_ver)),
        "RevDiff": "",
    })
    assert saved.status_code == 302
    doc.refresh_from_db()
    assert review_service.basic_state(doc)["stale"] is True
    confirm = editor_client.post(reverse("docs_review_correct", args=[doc.id]), {
        "target_status": "1", "comment": "确认新版正文", "next": f"/docs/{doc.id}/edit/",
    })
    assert _redirect_params(confirm).get("review_ok") == ["correct"]
    doc.refresh_from_db()
    assert int(doc.status) == 1
    assert int(doc.review_approved_ver) == int(doc.ver)
    assert review_service.basic_state(doc)["stale"] is False
    assert int(doc.review_round) == 2  # 同状态确认不换轮次

    # 已通过回退待审：开启新一轮并从第一阶段开始
    reopen = editor_client.post(reverse("docs_review_correct", args=[doc.id]), {
        "target_status": "0", "comment": "误点通过，回退重审", "next": f"/docs/{doc.id}/edit/",
    })
    assert _redirect_params(reopen).get("review_ok") == ["correct"]
    doc.refresh_from_db()
    assert int(doc.status) == 0
    assert int(doc.review_stage) == 1
    assert int(doc.review_round) == 3
    assert int(doc.review_approved_ver) == 0

    # 已是待审第一阶段时不能重复更正
    same = editor_client.post(reverse("docs_review_correct", args=[doc.id]), {
        "target_status": "0", "comment": "重复", "next": f"/docs/{doc.id}/edit/",
    })
    assert _redirect_params(same).get("review_err") == ["same_status"]

    # 改为未通过
    reject_fix = editor_client.post(reverse("docs_review_correct", args=[doc.id]), {
        "target_status": "2", "comment": "内容未核实",
    })
    assert _redirect_params(reject_fix).get("review_ok") == ["correct"]
    doc.refresh_from_db()
    assert int(doc.status) == 2
    assert int(doc.review_stage) == 0


def test_review_presets_editable_on_config_page(db):
    _admin, admin_client = _user_client("__rw_preset_admin__", "admin")
    _editor, editor_client = _user_client("__rw_preset_editor__", "editor")

    assert editor_client.get(reverse("review_flows")).status_code == 403
    page = admin_client.get(reverse("review_flows")).content.decode("utf-8")
    assert "审核常用意见" in page
    assert "请补充信息来源并核实" in page
    assert 'id="presetDialog"' in page
    assert 'aria-controls="presetDialog"' in page
    assert ReviewPreset.objects.exists()

    saved = admin_client.post(reverse("review_flows"), {
        "action": "save_presets",
        "presets": "请核实来源\n\n请补充配图\n请核实来源\n",
    })
    assert saved.status_code == 302
    assert list(
        ReviewPreset.objects.order_by("sortno", "id").values_list("text", flat=True)
    ) == ["请核实来源", "请补充配图"]

    list_html = admin_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "请核实来源" in list_html
    assert "请补充来源并核实" not in list_html

    too_long = admin_client.post(reverse("review_flows"), {
        "action": "save_presets", "presets": "长" * 61,
    })
    assert too_long.status_code == 200
    assert "单条常用意见不能超过 60 字" in too_long.content.decode("utf-8")
    assert ReviewPreset.objects.count() == 2

    cleared = admin_client.post(reverse("review_flows"), {
        "action": "save_presets", "presets": "",
    })
    assert cleared.status_code == 302
    assert not ReviewPreset.objects.exists()
    empty_list = admin_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "data-review-preset=" not in empty_list


def test_list_note_follows_latest_review_decision(db):
    _reporter, rep_client = _user_client("__rw_note_rep__", "reporter")
    _editor, editor_client = _user_client("__rw_note_editor__", "editor")
    doc = _save_doc(rep_client, "列表意见跟随测试稿")

    rejected = editor_client.post(reverse("docs_review_action", args=[doc.id]), {
        "decision": "reject", "comment": "请补充来源", "next": reverse("docs_list"),
    })
    assert _redirect_params(rejected).get("review_ok") == ["reject"]
    rejected_html = editor_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "请补充来源" in rejected_html
    assert "data-review-note-open" in rejected_html
    assert 'id="reviewNoteDialog"' in rejected_html

    rep_client.post(reverse("docs_review_resubmit", args=[doc.id]), {
        "next": reverse("docs_list"),
    })
    # 重新提交后、尚未审核时，不应继续回显上一轮驳回意见
    pending_html = editor_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "请补充来源" not in pending_html
    assert "data-review-note-open" not in pending_html

    # 通过并填写意见后，列表展示最新通过意见
    editor_client.post(reverse("docs_review_action", args=[doc.id]), {
        "decision": "approve", "comment": "可发", "next": reverse("docs_list"),
    })
    approved_html = editor_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "可发" in approved_html
    assert "请补充来源" not in approved_html

    # 审后改稿并复审确认时若未填写意见，也应清掉上一轮通过的意见摘要
    doc.refresh_from_db()
    editor_client.post(f"/docs/save/{doc.id}/", {
        "DocTitle": doc.title,
        "EditorContent": "<p>通过后改稿</p>",
        "gjdata": "",
        "doctype": doc.platform_id,
        "doctypeTouched": "1",
        "baseVer": str(int(doc.ver)),
        "rowVer": str(int(doc.row_ver)),
        "RevDiff": "",
    })
    editor_client.post(reverse("docs_review_action", args=[doc.id]), {
        "decision": "approve", "comment": "", "next": reverse("docs_list"),
    })
    confirmed_html = editor_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "可发" not in confirmed_html
    assert "data-review-note-open" not in confirmed_html


def test_review_comment_correction_keeps_audit_without_new_review_row(db):
    _reporter, rep_client = _user_client("__rw_fix_rep__", "reporter")
    editor, editor_client = _user_client("__rw_fix_editor__", "editor")
    doc = _save_doc(rep_client, "审核意见订正测试稿")

    editor_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "reject", "comment": "请补冲来源", "next": reverse("docs_list")},
    )
    assert DocReview.objects.filter(doc_id=doc.id).count() == 1
    review = DocReview.objects.filter(doc_id=doc.id).latest("id")

    history_url = reverse("docs_history", args=[doc.id]) + "?tab=review"
    page = editor_client.get(history_url).content.decode("utf-8")
    assert "订正意见" in page
    assert "请补冲来源" in page

    fixed = editor_client.post(
        reverse("docs_review_comment_correct", args=[doc.id, review.id]),
        {"comment": "请补充来源", "reason": "修正错别字", "next": history_url},
    )
    assert fixed.status_code == 302
    assert _redirect_params(fixed).get("review_ok") == ["comment_fixed"]

    # 不新增审核流水、不改状态/轮次，只就地更新当前意见并保留订正留痕
    assert DocReview.objects.filter(doc_id=doc.id).count() == 1
    review.refresh_from_db()
    doc.refresh_from_db()
    assert review.comment == "请补充来源"
    assert review.decision == "reject"
    assert int(doc.status) == 2
    edit = DocReviewEdit.objects.get(review_id=review.id)
    assert edit.before_comment == "请补冲来源"
    assert edit.after_comment == "请补充来源"
    assert edit.reason == "修正错别字"
    assert edit.editor_id == editor.id

    fixed_page = editor_client.get(history_url).content.decode("utf-8")
    assert "审核意见已订正" in fixed_page
    assert "订正记录（1 次）" in fixed_page
    assert "请补冲来源" in fixed_page
    assert "请补充来源" in fixed_page
    assert "修正错别字" in fixed_page

    # 列表只显示订正后的当前意见，不展示原文
    list_html = rep_client.get(reverse("docs_list")).content.decode("utf-8")
    assert "请补充来源" in list_html
    assert "请补冲来源" not in list_html

    # 无审核权限的记者不能订正
    denied = rep_client.post(
        reverse("docs_review_comment_correct", args=[doc.id, review.id]),
        {"comment": "记者乱改", "next": reverse("docs_list")},
    )
    assert denied.status_code == 302
    assert _redirect_params(denied).get("denied") == ["review"]
    review.refresh_from_db()
    assert review.comment == "请补充来源"

    # 空白或未变化的意见被拒绝
    empty = editor_client.post(
        reverse("docs_review_comment_correct", args=[doc.id, review.id]),
        {"comment": "   ", "next": history_url},
    )
    assert _redirect_params(empty).get("review_err") == ["comment_new"]
    same = editor_client.post(
        reverse("docs_review_comment_correct", args=[doc.id, review.id]),
        {"comment": "请补充来源", "next": history_url},
    )
    assert _redirect_params(same).get("review_err") == ["comment_same"]
    assert DocReviewEdit.objects.filter(review_id=review.id).count() == 1


def test_version_rollback_appends_revision_and_restores_content(db):
    _reporter, rep_client = _user_client("__rw_rb_rep__", "reporter")
    _editor, editor_client = _user_client("__rw_rb_editor__", "editor")
    doc = _save_doc(rep_client, "版本回滚测试稿", content="<p>初稿正文</p>")

    # 新建即 v1，有初始快照
    doc.refresh_from_db()
    assert int(doc.ver) == 1
    v1 = DocRevision.objects.get(doc_id=doc.id, ver=1)
    assert v1.kind == DocRevision.KIND_CREATE
    assert "初稿正文" in (v1.content or "")

    saved = rep_client.post(f"/docs/save/{doc.id}/", {
        "DocTitle": doc.title,
        "EditorContent": "<p>第二版正文</p>",
        "gjdata": "",
        "doctype": doc.platform_id,
        "doctypeTouched": "1",
        "baseVer": "1",
        "rowVer": str(int(doc.row_ver)),
        "RevDiff": "",
    })
    assert saved.status_code in (200, 302)
    doc.refresh_from_db()
    assert int(doc.ver) == 2
    v2 = DocRevision.objects.get(doc_id=doc.id, ver=2)
    assert "第二版正文" in (v2.content or "")

    # 退回后仍可回滚：回滚作为新版本追加，旧版本与审核状态不被覆盖
    editor_client.post(reverse("docs_review_action", args=[doc.id]), {
        "decision": "reject", "comment": "改乱了", "next": reverse("docs_list"),
    })
    history_url = reverse("docs_history", args=[doc.id]) + "?tab=rev"
    page = editor_client.get(history_url).content.decode("utf-8")
    assert "回滚到此版本" in page
    assert "新建" in page
    assert "初始版本快照" in page

    rolled = editor_client.post(reverse("docs_rollback", args=[doc.id]), {
        "rev_id": v1.id, "reason": "退回误改，恢复初稿",
    })
    assert rolled.status_code == 302
    params = _redirect_params(rolled)
    assert params.get("review_ok") == ["rollback"]
    assert params.get("rolled_ver") == ["3"]

    doc.refresh_from_db()
    assert int(doc.ver) == 3
    assert "初稿正文" in (doc.content or "")
    assert "第二版正文" not in (doc.content or "")
    assert int(doc.status) == 2
    v3 = DocRevision.objects.get(doc_id=doc.id, ver=3)
    assert v3.kind == DocRevision.KIND_ROLLBACK
    assert v3.note == "回滚至 v1：退回误改，恢复初稿"
    assert "初稿正文" in (v3.content or "")
    # 历史链条完整：v1/v2/v3 都在
    assert set(
        DocRevision.objects.filter(doc_id=doc.id).values_list("ver", flat=True)
    ) == {1, 2, 3}

    # 回滚记录在历史页展示，并保留再次回滚到 v2 的能力
    rolled_page = editor_client.get(rolled["Location"]).content.decode("utf-8")
    assert "稿件正文已回滚并生成新版本 v3" in rolled_page
    assert "回滚" in rolled_page
    assert "回滚至 v1：退回误改，恢复初稿" in rolled_page

    again = editor_client.post(reverse("docs_rollback", args=[doc.id]), {
        "rev_id": v1.id,
    })
    assert _redirect_params(again).get("review_err") == ["rollback_same"]

    back_to_v2 = editor_client.post(reverse("docs_rollback", args=[doc.id]), {
        "rev_id": v2.id, "reason": "恢复第二版",
    })
    assert _redirect_params(back_to_v2).get("rolled_ver") == ["4"]
    doc.refresh_from_db()
    assert int(doc.ver) == 4
    assert "第二版正文" in (doc.content or "")

    # 不存在的快照/版本报错
    bad = editor_client.post(reverse("docs_rollback", args=[doc.id]), {
        "rev_id": 99999999,
    })
    assert _redirect_params(bad).get("review_err") == ["rollback_target"]


def test_legacy_review_endpoint_and_permissions(db):
    _reporter, rep_client = _user_client("__rw_legacy_rep__", "reporter")
    _editor, editor_client = _user_client("__rw_legacy_editor__", "editor")
    reporter = OAUser.objects.get(username="__rw_legacy_rep__")

    doc = Doc.objects.create(
        title="旧入口兼容测试稿", reporter=reporter, platform_id="standard",
        status=0, ver=1, submitted_at=datetime.now(),
    )
    denied = rep_client.post(reverse("docs_review_action", args=[doc.id]), {
        "decision": "approve",
    })
    assert denied.status_code == 302 and "denied=review" in denied["Location"]

    legacy = editor_client.post(reverse("docs_review", args=[doc.id, 1]))
    assert legacy.status_code == 302
    doc.refresh_from_db()
    assert int(doc.status) == 1
    assert int(doc.review_approved_ver) == 1
    row = DocReview.objects.filter(doc_id=doc.id, decision="approve").first()
    assert row is not None and row.comment == ""

    # 保存稿件不改状态（即使旧表单恶意提交 status=2）
    saved = editor_client.post(
        f"/docs/save/{doc.id}/",
        {
            "DocTitle": doc.title,
            "EditorContent": "<p>保存不改状态</p>",
            "gjdata": "",
            "doctype": "standard",
            "doctypeTouched": "1",
            "status": "2",
            "baseVer": "1",
            "rowVer": str(int(doc.row_ver)),
            "RevDiff": "",
        },
    )
    assert saved.status_code == 302
    doc.refresh_from_db()
    assert int(doc.status) == 1
    assert int(doc.ver) == 2
    assert review_service.basic_state(doc)["stale"] is True


def test_editor_sidebar_review_records_and_recent_edit_highlight(db):
    """编辑页右栏直接展示审核记录与近期修改，并下发正文高亮数据。"""
    _reporter, rep_client = _user_client("__side_rep__", "reporter")
    _editor, editor_client = _user_client("__side_editor__", "editor")
    doc = _save_doc(rep_client, "侧栏记录测试稿", content="<p>第一版正文</p>")

    rejected = editor_client.post(
        reverse("docs_review_action", args=[doc.id]),
        {"decision": "reject", "comment": "请补充来源", "next": f"/docs/{doc.id}/edit/"},
    )
    assert rejected.status_code == 302

    doc.refresh_from_db()
    saved = rep_client.post(
        f"/docs/save/{doc.id}/",
        {
            "DocTitle": doc.title,
            "EditorContent": "<p>第一版正文</p><p>新增段落</p>",
            "gjdata": "",
            "doctype": doc.platform_id,
            "doctypeTouched": "1",
            "baseVer": str(int(doc.ver)),
            "rowVer": str(int(doc.row_ver)),
            "RevDiff": "",
        },
    )
    assert saved.status_code == 302
    doc.refresh_from_db()

    page = editor_client.get(reverse("docs_edit", args=[doc.id]))
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "审核记录" in html and "请补充来源" in html
    assert "修改记录" in html
    assert 'id="recentEditData"' in html
    payload = page.context["edit_highlight"]
    assert payload and payload["ver"] == int(doc.ver)
    assert any(
        change["t"] == "i" and "新增段落" in change.get("x", "")
        for change in payload["changes"]
    )
    assert 'data-rev-pick="%d"' % payload["id"] in html

    # 再次修改形成多条可切换的修改记录：默认综合高亮，列表可切换到单条
    doc.refresh_from_db()
    saved_again = rep_client.post(
        f"/docs/save/{doc.id}/",
        {
            "DocTitle": doc.title,
            "EditorContent": "<p>第一版正文</p><p>新增段落</p><p>再次修改</p>",
            "gjdata": "",
            "doctype": doc.platform_id,
            "doctypeTouched": "1",
            "baseVer": str(int(doc.ver)),
            "rowVer": str(int(doc.row_ver)),
            "RevDiff": "",
        },
    )
    assert saved_again.status_code == 302
    doc.refresh_from_db()
    page = editor_client.get(reverse("docs_edit", args=[doc.id]))
    html = page.content.decode("utf-8")
    highlights = page.context["revision_highlights"]
    assert len(highlights) >= 2
    assert page.context["default_highlight_mode"] == "all"
    assert 'data-rev-pick="all"' in html
    assert page.context["record_tab"] == "rev"
    assert page.context["side_tab"] == "records"
    assert page.context["large_revision_change"] is True
    assert "docRecordPane-rev" in html and "docRecordTab-review" in html
    assert "docSideTab-records" in html and "docSideTab-meta" in html
    assert "docSidePane-records" in html and "docSidePane-meta" in html
    assert any(
        change["t"] == "i" and "再次修改" in change.get("x", "")
        for item in highlights for change in item["changes"]
    )
