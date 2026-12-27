"""稿件列表与批量操作：列表筛选、审稿、删除、批量挂接标签。

由原 docs_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import re

from datetime import datetime
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, F, OuterRef, Q, Subquery, Window
from django.db.models.functions import RowNumber
from django.http import HttpResponseBadRequest, JsonResponse
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from django.views.decorators.http import require_GET, require_POST

from core.decorators import require_perm
from core.doclist import collaborator_map as _collaborator_map
from core.doclist import fmt_datetime as _fmt_datetime
from core.doclist import short_datetime as _short_datetime
from core.doclist import fmt_play_date as _fmt_play_date
from core.forms import (
    ArchiveApplyForm,
    ArchiveFilterForm,
    DocsBatchClassifyApplyForm,
    DocsBatchTagForm,
    DocsIdsForm,
)
from core import doc_classify, doclist, office_pdf, platforms as platform_service, rbac
from core import review as review_service
from core.doclist import restore as _restore, hard_delete as _hard_delete, soft_delete as _soft_delete
from core.doclist import tag_map as _tag_map

from core.models import (
    Doc, DocReporter, DocReview, DocTag, OAUser, RundownItem, SiteSetting, Tag,
)

from core import scope as doc_scope
from core.common import paginate, to_int

ROWS_PER_PAGE = 30  # 稿件表行高更矮，每页比 PAGE_SIZE(20) 多放一些
SORT_KEYS = {"id", "play", "submit", "reporter"}


def _reporter_options() -> list:
    """列表高级筛选的记者下拉项：只列出名下有稿件的主记者。"""
    reporter_ids = (
        Doc.objects.exclude(reporter_id__isnull=True)
        .values_list("reporter_id", flat=True)
        .distinct()
    )
    return list(
        OAUser.objects.filter(id__in=reporter_ids)
        .order_by("username")
        .only("id", "username")
    )


_REVDIFF_CLEAN = re.compile(r"[^\t\x1e\x1f\x20-\uffff]")
_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")

@login_required
def doc_list(request):
    denied = require_perm(request, "docs.view", raise_exception=True)
    if denied:
        return denied
    user = request.user
    sort_key = (request.GET.get("sort") or "").strip()
    sort_dir = (request.GET.get("dir") or "").strip()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"
    if sort_key not in SORT_KEYS:
        sort_key = ""
    # 可阅读范围（权限）与列表显示范围解耦：记者等可读他稿但列表默认只看本人，
    # 通过 `?scope=own|group|all` 在可阅读范围内切换；越界值回退默认范围。
    list_scope_choices = doc_scope.list_scope_choices(user)
    default_list_scope = doc_scope.default_list_scope(user)
    list_scope = doc_scope.resolve_list_scope(user, request.GET.get("scope"))

    # 可阅读范围统一由身份组权限决定（own/group/all）；原“仅本人”默认范围不再
    # 直接等于列表默认视图，避免记者为了使用扩展而切换编辑账号后列表变得杂乱。
    # 列表只取展示列：DocContent/DocPlain 是长文本，深分页（大 OFFSET）时
    # 每个被跳过的行都会被读取，携带大字段会把扫描成本放大几个数量级
    # （v1/gjgl.asp 当年同样因此把 SELECT d.* 改成了只取展示列）。
    # 存储池：默认只查热区（pool=0）；管理员可在站点设置开「包含冷备」
    include_archived = doclist.archive_include_enabled()
    # 存储池筛选：存储池页的「仅看此人冷备」等入口用 `?pool=1&reporter=N` 直达。
    # 不传时按站点开关（默认只看热区）；pool=all 表示热区与冷备都看。
    pool_filter = (request.GET.get("pool") or "").strip()
    reporter_filter = to_int(request.GET.get("reporter"), 0)
    # 平台筛选：优先平台编码，兼容旧参数 type/docType（含历史整数 0/1）
    platform_raw = (
        request.GET.get("platform")
        or request.GET.get("type")
        or request.GET.get("docType")
        or ""
    ).strip()
    selected_platform = (
        platform_service.resolve_platform(platform_raw) if platform_raw else None
    )
    type_filter = selected_platform["code"] if selected_platform else ""
    # 审核状态筛选：沿用聚合 status 的 0/1/2；待审多阶段稿件同为 0
    status_raw = (request.GET.get("status") or "").strip()
    status_filter = status_raw if status_raw in ("0", "1", "2") else ""
    rd_raw = (request.GET.get("rd") or "").strip()
    rd_filter = rd_raw if rd_raw in ("0", "1") else ""
    col_filter = (request.GET.get("col") or "").strip()[:50]
    queryset = (Doc.objects.select_related("platform")
                .filter(doc_scope.list_filter_q(user, list_scope))
                .defer("content", "plain"))
    if pool_filter in ("0", "1", "all"):
        queryset = queryset.filter(deleted_at__isnull=True)
        if pool_filter == "1":
            queryset = queryset.filter(pool=1)
        elif pool_filter == "0":
            queryset = queryset.filter(pool=0)
    else:
        queryset = queryset.filter(doclist.pool_q(include_archived))
    if reporter_filter:
        queryset = queryset.filter(reporter_id=reporter_filter)
    if selected_platform:
        queryset = queryset.filter(platform_service.doc_filter(selected_platform))
    if status_filter == "0":
        queryset = queryset.filter(Q(status=0) | Q(status__isnull=True))
    elif status_filter in ("1", "2"):
        queryset = queryset.filter(status=int(status_filter))
    if rd_filter:
        linked_ids = RundownItem.objects.filter(
            doc_id__isnull=False
        ).values("doc_id")
        if rd_filter == "1":
            queryset = queryset.filter(id__in=linked_ids)
        else:
            queryset = queryset.exclude(id__in=linked_ids)
    if col_filter:
        # 栏目筛选：稿件分类栏目（Tag kind=4），与播出选用栏目分开
        queryset = queryset.filter(
            id__in=DocTag.objects.filter(
                tag__kind=Tag.KIND_COLUMN, tag__name=col_filter
            ).values("doc_id")
        )

    reporter_name = Subquery(
        OAUser.objects.filter(pk=OuterRef("reporter_id")).values("username")[:1]
    )
    queryset = queryset.annotate(reporter_name=reporter_name)
    if sort_key == "play":
        order = F("play_at").asc(nulls_last=True) if sort_dir == "asc" else F("play_at").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "submit":
        order = F("submitted_at").asc(nulls_last=True) if sort_dir == "asc" else F("submitted_at").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "reporter":
        order = F("reporter_name").asc(nulls_last=True) if sort_dir == "asc" else F("reporter_name").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "id":
        queryset = queryset.order_by("id" if sort_dir == "asc" else "-id")
    else:
        queryset = queryset.order_by("-id")

    # 页码：新名 page 优先，旧名 iPageNum 兼容（老书签/外链不失效）
    page_raw = request.GET.get("page") or request.GET.get("iPageNum")
    docs, page, total_pages, total = paginate(queryset, page_raw, ROWS_PER_PAGE)
    doc_ids = [d.id for d in docs]
    tags = _tag_map(doc_ids)
    collaborators = _collaborator_map(doc_ids, {d.id: d.reporter_id for d in docs})
    round_map = {d.id: int(d.review_round or 1) for d in docs}
    latest_review_map = {}
    if doc_ids:
        # 取当前轮次最新一条流水（无论是否有意见）：后续通过未填意见时，
        # 不能继续回显更早的驳回意见，否则编辑会误以为稿件仍被驳回。
        by_round: dict[int, list[int]] = {}
        for doc_id, round_no in round_map.items():
            by_round.setdefault(round_no, []).append(doc_id)
        for round_no, round_ids in by_round.items():
            for note in (
                DocReview.objects.filter(doc_id__in=round_ids, round=round_no)
                .annotate(
                    rn=Window(
                        expression=RowNumber(),
                        partition_by=[F("doc_id")],
                        order_by=F("id").desc(),
                    )
                )
                .filter(rn=1)
                .values(
                    "doc_id", "round", "decision", "comment",
                    "reviewer_name", "created_at",
                )
            ):
                latest_review_map[int(note["doc_id"])] = note

    rows = []
    review_snapshot = review_service.load_snapshot()
    # 列表逐行判定编辑权时先批量取合作记者，避免每行一次 EXISTS 查询
    can_edit_any = rbac.has_perm(user, "docs.edit.any")
    can_edit_own = rbac.has_perm(user, "docs.edit.own")
    own_collab_ids: set[int] = set()
    if not can_edit_any and can_edit_own and doc_ids:
        own_collab_ids = set(
            DocReporter.objects.filter(doc_id__in=doc_ids, user_id=user.id)
            .values_list("doc_id", flat=True)
        )
    for doc in docs:
        state = review_service.basic_state(doc, review_snapshot)
        status = state["status"]
        dtype = doc.platform_id or platform_service.default_code()
        platform = platform_service.platform_for_doc(doc.platform)
        note = latest_review_map.get(doc.id) or {}
        note_decision = note.get("decision") or ""
        note_label = review_service.DECISION_LABELS.get(note_decision, "")
        note_comment = (note.get("comment") or "").strip()
        note_reviewer = note.get("reviewer_name") or ""
        note_time = _fmt_datetime(note.get("created_at"))
        status_hint = state["status_text"]
        if state["stale"]:
            status_hint += "（审后已改稿）"
        if state["status_tip"] and state["status_tip"] != state["status_text"]:
            status_hint += " · " + state["status_tip"]
        rows.append(
            {
                "id": doc.id,
                "title": doc.title or "",
                "submit": _fmt_datetime(doc.submitted_at),
                "play": _fmt_play_date(doc.play_at),
                "submit_short": _short_datetime(_fmt_datetime(doc.submitted_at)),
                "play_short": _short_datetime(_fmt_play_date(doc.play_at)),
                "reporter": doc.reporter_name or "未知记者",
                "status": status,
                "status_text": state["status_text"],
                "status_tip": state["status_tip"],
                "status_hint": status_hint,
                "review_alert": bool(
                    state["stale"]
                    or note_decision == review_service.DECISION_CORRECT
                ),
                "review_stale": state["stale"],
                "review_stale_tip": state["stale_tip"],
                "review_approved_ver": state["approved_ver"],
                "review_ver": state["ver"],
                "review_stage_name": state["stage_name"],
                "review_stage_order": state["stage_order"],
                "review_round": state["round"],
                "review_flow_name": state["flow_name"],
                "can_review": review_service.can_act(
                    user, doc, review_snapshot, state
                ),
                "review_note": note_comment,
                "review_note_label": note_label,
                "review_note_decision": note_decision,
                "review_note_tone": review_service.DECISION_TONES.get(
                    note_decision, "secondary"
                ),
                "review_note_reviewer": note_reviewer,
                "review_note_time": note_time,
                "type": dtype,
                "platform_code": platform["code"],
                "platform_name": platform["name"],
                "platform_color": platform["color"],
                "platform_icon": platform["icon"],
                "tags": tags.get(doc.id, []),
                "extra_count": collaborators.get(doc.id, {}).get("count", 0),
                "extra_names": "、".join(collaborators.get(doc.id, {}).get("names", [])),
                # 无编辑权时列表显示「阅读」而非「编辑」（避免点进去才被拒）
                "can_edit": (
                    can_edit_any
                    or (
                        can_edit_own
                        and (doc.reporter_id == user.id or doc.id in own_collab_ids)
                    )
                ),
                # 冷备标记：仅在「纳入查询」或显式 pool 筛选时可能出现，给行加标识
                "cold": int(doc.pool or 0) == 1,
            }
        )

    current_sort = sort_key or "id"
    next_dir = "asc" if sort_dir == "desc" else "desc"

    # 筛选条件要带进排序链接与分页链接，否则翻页/换序会把筛选丢掉
    base_params = []
    if list_scope != default_list_scope:
        base_params.append("scope=%s" % list_scope)
    if pool_filter:
        base_params.append("pool=%s" % pool_filter)
    if reporter_filter:
        base_params.append("reporter=%d" % reporter_filter)
    if type_filter:
        base_params.append("platform=%s" % type_filter)
    if status_filter:
        base_params.append("status=%s" % status_filter)
    if rd_filter:
        base_params.append("rd=%s" % rd_filter)
    if col_filter:
        base_params.append("col=%s" % col_filter)
    filter_qs = ("&".join(base_params) + "&") if base_params else ""
    sort_params = list(base_params)
    if sort_key:
        sort_params += ["sort=%s" % sort_key, "dir=%s" % sort_dir]
    page_base = ("?" + "&".join(sort_params) + "&page=") if sort_params else "?page="

    filter_bits = []
    if list_scope != default_list_scope:
        filter_bits.append("范围：%s" % doc_scope.list_scope_label(list_scope))
    if reporter_filter:
        name = (
            OAUser.objects.filter(pk=reporter_filter)
            .values_list("username", flat=True).first() or ("#%d" % reporter_filter)
        )
        filter_bits.append("记者：%s" % name)
    if selected_platform:
        filter_bits.append("平台：%s" % selected_platform["name"])
    if status_filter:
        filter_bits.append("状态：%s" % {
            "0": "未审/审核中", "1": "已通过", "2": "未通过",
        }[status_filter])
    if pool_filter in ("0", "1", "all"):
        filter_bits.append("存储池：%s" % {
            "1": "仅冷备", "0": "仅热区", "all": "热区 + 冷备",
        }[pool_filter])
    if rd_filter:
        filter_bits.append("节目单：%s" % ("已入节目单" if rd_filter == "1" else "未入节目单"))
    if col_filter:
        filter_bits.append("栏目：%s" % col_filter)
    filter_note = " / ".join(filter_bits)
    filter_count = len(filter_bits)

    # 页头范围提示：单一只读范围沿用“当前可见范围”；有列表筛选时显示当前列表
    # 范围并说明可阅读范围，避免把默认“我的稿件”误解成权限被收窄。
    if len(list_scope_choices) == 1:
        scope_label = doc_scope.short_note(user) or doc_scope.list_scope_label(list_scope)
        scope_note = doc_scope.note(user)
    else:
        scope_label = "列表：%s" % doc_scope.list_scope_label(list_scope)
        scope_note = (
            "当前列表范围：%s；可阅读范围：%s。可在筛选器中切换范围。"
            % (
                doc_scope.list_scope_label(list_scope),
                doc_scope.title_of(doc_scope.scope_of(user)),
            )
        )

    denied_messages = {
        "edit": "无稿件编辑权限：仅可编辑本人采写或参与合作的稿件",
        "review": "无审稿权限，无法执行审核操作",
        "del": "无删除权限，无法删除稿件",
        "area": "无管理区域访问权限，已返回稿件库",
        "view": "无权查看该稿件：不在当前可见范围内",
    }
    denied_msg = denied_messages.get((request.GET.get("denied") or "").strip(), "")
    review_err_code = (request.GET.get("review_err") or "").strip()
    review_err_msg = review_service.ERROR_MESSAGES.get(review_err_code, "")
    review_ok_code = (request.GET.get("review_ok") or "").strip()
    review_ok_msg = review_service.SUCCESS_MESSAGES.get(review_ok_code, "")
    can_edit_any = rbac.has_perm(user, "docs.edit.any")
    if can_edit_any:
        newest_doc_id = Doc.objects.order_by("-id").values_list("id", flat=True).first() or 0
    else:
        newest_doc_id = 0

    return render(
        request,
        "docs/list.html",
        {
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "is_editor": can_edit_any,
            "scope_note": scope_note,
            "scope_label": scope_label,
            "list_scope": list_scope,
            "list_scope_choices": list_scope_choices,
            "default_list_scope": default_list_scope,
            "newdoc_alert": can_edit_any,
            "newest_doc_id": newest_doc_id,
            "denied_msg": denied_msg,
            "review_err_msg": review_err_msg,
            "review_ok_msg": review_ok_msg,
            "review_reject_presets": review_service.reject_presets(),
            "status_filter": status_filter,
            "rd_filter": rd_filter,
            "col_filter": col_filter,
            "col_filter_options": list(
                Tag.objects.filter(kind=Tag.KIND_COLUMN).order_by("id")
                .values_list("name", flat=True)
            ),
            "sort_key": sort_key,
            "sort_dir": sort_dir,
            "current_sort": current_sort,
            "next_dir": next_dir,
            "page_base": page_base,
            "filter_qs": filter_qs,
            "filter_note": filter_note,
            "filter_count": filter_count,
            "pool_filter": pool_filter,
            "reporter_filter": reporter_filter,
            "reporter_options": _reporter_options(),
            "type_filter": type_filter,
            "next_url": request.get_full_path(),
            "odf_available": office_pdf.available(),
            "tag_options": list(Tag.objects.exclude(kind=1).order_by("kind", "id")),
            "platform_options": platform_service.choices(),
            "platform_filter_options": platform_service.choices(
                current_code=type_filter
            ),
            "batch_msg": _classify_msg(request),
        },
    )

@require_POST
@login_required
def doc_batch_tag(request):
    """批量挂接标签；可同时指定平台。平台与标签共用「批量归类」权限。"""
    denied = require_perm(request, "docs.tag")
    if denied:
        return denied
    form = DocsBatchTagForm(request.POST)
    form.is_valid()
    ids = form.cleaned_data["ids"]
    tag_id = form.cleaned_data["tagid"]
    platform_raw = form.cleaned_data["platform"]
    chosen_platform = (
        platform_service.resolve_platform(platform_raw) if platform_raw else None
    )
    apply_platform = chosen_platform is not None
    next_url = form.cleaned_data["next"]
    tag = Tag.objects.filter(pk=tag_id).first() if tag_id else None
    tag_valid = tag is not None and to_int(tag.kind, 3) in (2, 3, 4)
    if not ids or (not tag_valid and not apply_platform) or (tag is not None and not tag_valid):
        separator = "&" if "?" in next_url else "?"
        return redirect(f"{next_url}{separator}tagged=bad")
    existing = set(
        Doc.objects.filter(
            id__in=ids, deleted_at__isnull=True
        ).filter(doc_scope.filter_q(request.user)).values_list("id", flat=True)
    )
    targets = [doc_id for doc_id in ids if doc_id in existing]
    with transaction.atomic():
        if apply_platform:
            Doc.objects.filter(id__in=targets).update(
                platform_id=chosen_platform["code"]
            )
        if tag_valid:
            kind = to_int(tag.kind, 3)
            if kind == 2:
                # 同类别标签互斥：按 doc_id 集合一次删除，而不是逐篇 DELETE
                DocTag.objects.filter(
                    doc_id__in=targets,
                    tag_id__in=Tag.objects.filter(kind=2).values("id"),
                ).delete()
            # 批量挂接：N 篇一次往返（原实现逐篇 INSERT），ignore_conflicts 等价于
            # 原来的 ON DUPLICATE KEY UPDATE（已存在的关联直接跳过）
            DocTag.objects.bulk_create(
                [DocTag(doc_id=doc_id, tag_id=tag_id) for doc_id in targets],
                ignore_conflicts=True,
            )
    separator = "&" if "?" in next_url else "?"
    extra = "&platform_changed=1" if apply_platform else ""
    return redirect(f"{next_url}{separator}tagged={len(existing)}{extra}")


def _classify_msg(request) -> str:
    """批量归类/挂接后的统一提示。"""
    if (request.GET.get("classified") or "") == "1":
        return (
            "已按规则处理 %s 篇：更新平台 %s 篇、类型标签 %s 篇、追加专栏 %s 条。"
            % (
                to_int(request.GET.get("scanned"), 0),
                to_int(request.GET.get("platform"), 0),
                to_int(request.GET.get("type"), 0),
                to_int(request.GET.get("columns"), 0),
            )
        )
    tagged = request.GET.get("tagged") or ""
    if tagged.isdigit():
        if request.GET.get("platform_changed") == "1":
            return f"已为 {tagged} 篇稿件更新平台并处理标签。"
        return f"已为 {tagged} 篇稿件挂接标签。"
    if tagged == "bad":
        return "标签无效，未执行挂接。"
    return ""


@require_GET
@login_required
def docs_batch_classify_preview(request):
    """批量归类预览：按规则计算选中稿件的建议，不写库。"""
    user = request.user
    if not rbac.has_perm(user, "docs.tag"):
        return JsonResponse(
            {"ok": False, "msg": "无批量归类权限"},
            status=403,
            json_dumps_params={"ensure_ascii": False},
        )
    form = DocsIdsForm(request.GET, max_count=100)
    if not form.is_valid():
        return JsonResponse(
            {"ok": False, "msg": form.first_error},
            status=400,
            json_dumps_params={"ensure_ascii": False},
        )
    ids = form.cleaned_data["ids"]
    rules = doc_classify.load_rules()
    need_signals = doc_classify.rules_need_signals(rules)
    fields = ["id", "title", "title_plain", "plain", "platform_id"]
    if need_signals:
        fields.append("content")
    found = {
        int(doc["id"]): doc
        for doc in (
            Doc.objects.filter(id__in=ids, deleted_at__isnull=True)
            .filter(doc_scope.filter_q(user))
            .values(*fields)
        )
    }
    docs = [found[doc_id] for doc_id in ids if doc_id in found]
    rows = doc_classify.preview_docs(docs, rules)
    response = JsonResponse(
        {"ok": True, "rows": rows, "max": 100},
        json_dumps_params={"ensure_ascii": False},
    )
    response["Cache-Control"] = "no-store"
    return response


@require_POST
@login_required
def docs_batch_classify_apply(request):
    """批量归类应用：按规则或手工选项写回平台与标签。"""
    denied = require_perm(request, "docs.tag")
    if denied:
        return denied
    form = DocsBatchClassifyApplyForm(request.POST)
    form.is_valid()
    ids = form.cleaned_data["ids"]
    next_url = form.cleaned_data["next"]
    visible = set(
        Doc.objects.filter(id__in=ids, deleted_at__isnull=True)
        .filter(doc_scope.filter_q(request.user))
        .values_list("id", flat=True)
    )
    ids = [doc_id for doc_id in ids if doc_id in visible]
    if not ids:
        separator = "&" if "?" in next_url else "?"
        return redirect(f"{next_url}{separator}classified=1&scanned=0&platform=0&type=0&columns=0")
    rules = doc_classify.load_rules()
    summary = doc_classify.apply_classification(
        ids,
        rules,
        apply_platform=form.cleaned_data["apply_platform"],
        apply_type=form.cleaned_data["apply_type"],
        apply_columns=form.cleaned_data["apply_columns"],
        fill_type_only=form.cleaned_data["fill_type_only"],
    )
    separator = "&" if "?" in next_url else "?"
    return redirect(
        f"{next_url}{separator}classified=1&scanned={summary['scanned']}"
        f"&platform={summary['platform_changed']}&type={summary['type_changed']}"
        f"&columns={summary['columns_added']}"
    )

def _safe_next(request, raw: str, default: str) -> str:
    """校验回跳地址，避免开放重定向；仅允许站内相对路径或同主机地址。"""
    candidate = (raw or "").strip()
    if not candidate:
        return default
    if not url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return default
    return candidate


def _with_query(url: str, **params) -> str:
    """在跳转地址上追加/覆盖查询参数（不保留旧的一次性提示参数）。"""
    parts = urlsplit(url)
    query = [
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key not in params and key not in ("review_err", "review_ok")
    ]
    query.extend((key, str(value)) for key, value in params.items() if value)
    return urlunsplit((
        parts.scheme, parts.netloc, parts.path,
        urlencode(query), parts.fragment,
    ))


def _review_error_redirect(request, doc_id: int, code: str, raw_next: str = ""):
    default = reverse("docs_list")
    next_url = _safe_next(request, raw_next, default)
    return redirect(_with_query(next_url, review_err=code))


@require_POST
@login_required
def doc_review(request, doc_id: int, st: int):
    """旧版列表快捷审稿入口（兼容既有书签/脚本）：1=通过 2=不通过。"""
    denied = require_perm(request, "docs.review", denied_url="/docs/?denied=review")
    if denied:
        return denied
    if st not in (1, 2):
        return HttpResponseBadRequest("审稿状态不合法")
    get_object_or_404(Doc, pk=doc_id, deleted_at__isnull=True)
    decision = review_service.DECISION_APPROVE if st == 1 else review_service.DECISION_REJECT
    try:
        review_service.apply_action(
            doc_id, request.user, decision, "", require_comment=False
        )
    except review_service.ReviewError as exc:
        return _review_error_redirect(request, doc_id, exc.code)
    return redirect("docs_list")


@require_POST
@login_required
def doc_review_action(request, doc_id: int):
    """审核动作：通过/不通过（带审核意见），成功后回到来源页面。"""
    denied = require_perm(request, "docs.review", denied_url="/docs/?denied=review")
    if denied:
        return denied
    get_object_or_404(Doc, pk=doc_id, deleted_at__isnull=True)
    decision = (request.POST.get("decision") or "").strip()
    if decision not in (
        review_service.DECISION_APPROVE, review_service.DECISION_REJECT,
    ):
        return HttpResponseBadRequest("审核动作不合法")
    try:
        review_service.apply_action(
            doc_id, request.user, decision,
            request.POST.get("comment") or "", require_comment=True,
        )
    except review_service.ReviewError as exc:
        return _review_error_redirect(
            request, doc_id, exc.code, request.POST.get("next") or ""
        )
    next_url = _safe_next(
        request, request.POST.get("next") or "", reverse("docs_list")
    )
    return redirect(_with_query(next_url, review_ok=decision))


@require_POST
@login_required
def doc_review_correct(request, doc_id: int):
    """容错更正审核状态（待审/已通过/未通过），必须填写原因并写入审核记录。"""
    denied = require_perm(request, "docs.review", denied_url="/docs/?denied=review")
    if denied:
        return denied
    get_object_or_404(Doc, pk=doc_id, deleted_at__isnull=True)
    try:
        review_service.correct_status(
            doc_id, request.user,
            request.POST.get("target_status"), request.POST.get("comment") or "",
        )
    except review_service.ReviewError as exc:
        return _review_error_redirect(
            request, doc_id, exc.code, request.POST.get("next") or ""
        )
    next_url = _safe_next(
        request, request.POST.get("next") or "", reverse("docs_list")
    )
    return redirect(_with_query(
        next_url, review_ok=review_service.DECISION_CORRECT
    ))


@require_POST
@login_required
def doc_review_comment_correct(request, doc_id: int, review_id: int):
    """订正已写入的审核意见：保留原/新文本留痕，不新增审核流水。"""
    denied = require_perm(request, "docs.review", denied_url="/docs/?denied=review")
    if denied:
        return denied
    doc = get_object_or_404(Doc, pk=doc_id, deleted_at__isnull=True)
    default = reverse("docs_history", args=[doc_id]) + "?tab=review"
    try:
        review_service.correct_review_comment(
            review_id, request.user,
            request.POST.get("comment") or "",
            request.POST.get("reason") or "",
            doc_id=doc.id,
        )
    except review_service.ReviewError as exc:
        return _review_error_redirect(
            request, doc_id, exc.code, request.POST.get("next") or default
        )
    next_url = _safe_next(request, request.POST.get("next") or "", default)
    return redirect(_with_query(next_url, review_ok="comment_fixed"))


@require_POST
@login_required
def doc_review_resubmit(request, doc_id: int):
    """未通过稿件重新提交审核：记者/有编辑权者发起，轮次 +1。"""
    get_object_or_404(Doc, pk=doc_id, deleted_at__isnull=True)
    default = reverse("docs_edit", args=[doc_id])
    try:
        review_service.resubmit(doc_id, request.user)
    except review_service.ReviewError as exc:
        return _review_error_redirect(
            request, doc_id, exc.code, request.POST.get("next") or default
        )
    next_url = _safe_next(
        request, request.POST.get("next") or "", default
    )
    return redirect(_with_query(
        next_url, review_ok=review_service.DECISION_RESUBMIT
    ))

@require_POST
@login_required
def doc_delete(request, doc_id: int):
    denied = require_perm(request, "docs.delete", denied_url="/docs/?denied=del")
    if denied:
        return denied
    doc = get_object_or_404(Doc, pk=doc_id, deleted_at__isnull=True)
    if not doc_scope.can_see(request.user, doc):
        return redirect(reverse("docs_list") + "?denied=view")
    # 软删除：进回收站（30 天惰性彻底删除）；彻底删除在回收站页由管理员执行
    _soft_delete(doc_id, request.user.id)
    return redirect("docs_list")


@login_required
def recycle_view(request):
    denied = require_perm(request, "docs.recycle.view")
    if denied:
        return denied
    """回收站：软删稿列表（只读），可恢复/彻底删除（需 docs.recycle.restore）。"""
    # 超期稿件由管理命令 purge_recycle 定时彻底删除；GET 页面不再写库。
    expired = 0
    qs = Doc.objects.filter(deleted_at__isnull=False)
    total = qs.count()
    rows = list(qs.order_by("-deleted_at").values("id", "title", "deleted_at", "deleted_by_id")[:200])
    deleted_by = {
        u.id: u.username
        for u in OAUser.objects.filter(id__in=[r["deleted_by_id"] for r in rows if r["deleted_by_id"]])
    }
    for r in rows:
        r["deleted_by_name"] = deleted_by.get(r["deleted_by_id"], "—")
    return render(
        request,
        "docs/recycle.html",
        {"rows": rows, "total": total, "expired": expired,
         "can_restore": rbac.has_perm(request.user, "docs.recycle.restore")},
    )


@login_required
@require_POST
def recycle_restore(request, doc_id: int):
    denied = require_perm(request, "docs.recycle.restore")
    if denied:
        return denied
    from core import syslog

    doc = (
        Doc.objects.filter(pk=doc_id, deleted_at__isnull=False)
        .only("id", "title").first()
    )
    if doc is not None:
        with transaction.atomic():
            _restore(doc_id)
            title = doc.title or ""
            syslog.log_event(
                actor=request.user, category="doc", action="doc.recycle.restore",
                summary="从回收站恢复稿件 #%d「%s」" % (doc_id, title),
                target_type="doc", target_id=doc_id, target_label=title,
            )
    return redirect("recycle_view")


@login_required
@require_POST
def recycle_purge(request, doc_id: int):
    denied = require_perm(request, "docs.recycle.restore")
    if denied:
        return denied
    from core import syslog

    doc = (
        Doc.objects.filter(pk=doc_id, deleted_at__isnull=False)
        .only("id", "title").first()
    )
    if doc is not None:
        with transaction.atomic():
            _hard_delete(doc_id)
            title = doc.title or ""
            syslog.log_event(
                actor=request.user, category="doc", action="doc.recycle.purge",
                summary="彻底删除回收站稿件 #%d「%s」" % (doc_id, title),
                target_type="doc", target_id=doc_id, target_label=title,
            )
    return redirect("recycle_view")


def _archive_filters(data) -> tuple:
    """解析归档条件（GET 预览与 POST 执行共用同一解析）。"""
    form = ArchiveFilterForm(data if data is not None else {})
    form.is_valid()
    return form.result()


@login_required
def archive_view(request):
    """存储池管理：一个选择面 + 一份台账。

    页面只留两段：① 归档范围（记者总览表即多选名单；同一区块可切到按播出日期）；
    ② 操作台账。合并的理由：总览与多选名单本来就是同一批记者，分开等于把名单
    列两遍，人越多越难对照；勾选列也正好承接原来逐行的「归档 / 还原」动作。

    记者口径不再单独做「命中预览」——表格里已给出每人的热区/冷备篇数，勾选条
    实时汇总，直接提交即可；日期口径才需要一次「查询命中」再执行。
    """
    denied = require_perm(request, "docs.archive.manage", raise_exception=True)
    if denied:
        return denied
    include_archived = doclist.archive_include_enabled()
    result = request.GET.get("result", "")
    scope_mode = "date" if (request.GET.get("mode") or "") == "date" else "reporter"
    kw = (request.GET.get("kw") or "").strip()
    date_from = (request.GET.get("from") or "").strip()
    date_to = (request.GET.get("to") or "").strip()
    # 台账「复用条件」会带回 ?reporters=1,2：复原勾选，而不是再给一份重复的预览
    selected_ids = [to_int(v, 0) for v in request.GET.getlist("reporters") if to_int(v, 0)]

    pool_stats = doclist.pool_stats_by_reporter()
    reporters = []
    for person in OAUser.objects.order_by("id"):
        stat = pool_stats.get(person.id, {})
        hot, cold = int(stat.get("hot", 0)), int(stat.get("cold", 0))
        reporters.append({
            "id": person.id,
            "name": person.username or ("#%d" % person.id),
            "hot": hot,
            "cold": cold,
            "total": hot + cold,
            "last_submit": (str(stat.get("last_submit") or ""))[:10] or "—",
            # 入库时间来自稿件本身（两种归档口径都成立）
            "pool_at": stat.get("last_at"),
        })
    totals = {
        "hot": sum(r["hot"] for r in reporters),
        "cold": sum(r["cold"] for r in reporters),
    }
    totals["total"] = totals["hot"] + totals["cold"]

    # 只列有稿件的账号：没有稿件的账号归档/还原都无意义，只会把名单拉长
    rows = [r for r in reporters if r["total"]]
    if kw:
        needle = kw.lower()
        rows = [r for r in rows if needle in r["name"].lower()]
    # 冷备多的排前面：管理员最想先看到谁已经在里面
    rows.sort(key=lambda r: (-r["cold"], r["id"]))

    selected = set(selected_ids)
    selected_rows = [r for r in rows if r["id"] in selected]
    selected_hot = sum(r["hot"] for r in selected_rows)
    selected_cold = sum(r["cold"] for r in selected_rows)

    preview = None
    date_error = ""
    if scope_mode == "date" and (date_from or date_to):
        _, q, desc = _archive_filters(request.GET)
        if q is None:
            date_error = desc
        else:
            base = Doc.objects.filter(q).exclude(deleted_at__isnull=False)
            # 同时给出热区/冷备拆分：全是冷备时「移入」没有意义，全在热区时「移回」也没有
            agg = base.aggregate(total=Count("id"), cold=Count("id", filter=Q(pool=1)))
            count, cold = int(agg["total"] or 0), int(agg["cold"] or 0)
            preview = {"count": count, "cold": cold, "hot": count - cold, "desc": desc}

    return render(
        request,
        "docs/archive.html",
        {"rows": rows, "totals": totals, "scope_mode": scope_mode, "kw": kw,
         "selected_ids": selected_ids, "selected_count": len(selected_rows),
         "selected_hot": selected_hot, "selected_cold": selected_cold,
         "date_from": date_from, "date_to": date_to, "date_error": date_error,
         "logs": doclist.recent_pool_logs(10),
         "include_archived": include_archived,
         "result_level": request.GET.get("level", ""),
         "preview": preview, "result": result},
    )


@login_required
@require_POST
def archive_apply(request):
    """存储池动作：archive/restore 批量改 pool；set_include 存全站开关。

    批量改动与台账写入放在**同一事务**：要么都生效，要么都不生效。否则会出现
    「稿件进了冷备池、台账却没记」这种事后无法追溯的状态。
    """
    denied = require_perm(request, "docs.archive.manage")
    if denied:
        return denied
    form = ArchiveApplyForm(request.POST)
    form.is_valid()
    action = form.cleaned_data["action"]

    if action == "set_include":
        # 「把冷备池纳入查询」是站点级开关（site_settings.archive_include）
        on = "1" if form.cleaned_data["on"] == "1" else ""
        with transaction.atomic():
            SiteSetting.objects.update_or_create(
                setting_key="archive_include", defaults={"setting_value": on}
            )
            doclist.log_pool_op(
                request.user, "include", mode="site",
                cond_text="纳入查询：%s" % ("开" if on else "关"),
            )
        result = "已%s把冷备池纳入查询。" % ("" if on else "取消")
        return redirect(reverse("archive_view") + "?result=" + quote(result))

    if action not in ("archive", "restore"):
        return redirect(reverse("archive_view"))
    mode, q, desc = form.result()
    if q is None:
        # 空选择/非法日期不能静默跳回（用户会以为点了没反应）：把原因带回页面
        return redirect(reverse("archive_view") + "?result=" + quote(desc) + "&level=warn")

    reporter_ids = form.reporter_ids()
    date_from, date_to = form.date_range()

    into_pool = 1 if action == "archive" else 0
    with transaction.atomic():
        n = (Doc.objects.filter(q).exclude(deleted_at__isnull=False)
             .update(pool=into_pool, pool_at=(datetime.now() if into_pool else None)))
        doclist.log_pool_op(
            request.user, action, mode=mode, cond_text=desc, doc_count=n,
            reporter_ids=reporter_ids, date_from=date_from, date_to=date_to,
        )
    result = "%s：%d 篇已%s冷备池。" % (
        desc, n, "移入" if action == "archive" else "移出")
    return redirect(reverse("archive_view") + "?result=" + quote(result))
