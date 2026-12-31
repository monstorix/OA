"""稿件编辑：编辑页、保存、编辑锁、修订记录、冲突处理。

由原 docs_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import difflib
import html as html_lib
import json
import re

from datetime import datetime, time, timedelta
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import BooleanField, Case, Count, F, Max, Q, Value, When
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render

from django.utils.html import escape
from django.views.decorators.http import require_POST

import logging

logger = logging.getLogger("oa.docs")

from core import office_pdf
from core.decorators import require_perm
from core.forms import DocClassifyPreviewForm, DocSaveForm

from core.doclist import next_doc_id
from core.doclist import fmt_datetime as _fmt_datetime

from core.models import (
    Doc, DocEditTabLock, DocReporter, DocRevision, DocReview, DocTag, OAUser,
    Rundown, RundownItem, Tag,
)
from core.tagconfig import tag_color as _tag_color
from core.common import to_int, user_exists
from core import doc_classify, htmlsan, platforms as platform_service, rbac as _rbac
from core import reporter_match, review as review_service

_TAB_RE = re.compile(r"[^A-Za-z0-9_.:-]")
# 稿件活跃期：半年内有投稿、或仍有热区稿件（未进冷备池）的作者默认显示在
# 作者管理弹窗中；全部稿件已冷备且久未投稿的账号默认收起，搜索或勾选「显示全部」可查。
REPORTER_ACTIVE_DAYS = 180
# 右侧栏「审改记录 / 元数据」页签的默认落点：大面积修改或待处理审核优先展示记录
SIDEBAR_LARGE_EDIT_CHARS = 120
SIDEBAR_LARGE_EDIT_POINTS = 6
SIDEBAR_LARGE_EDIT_RATIO = 0.12


def _safe_next_path(raw: str) -> str:
    """只接受稿件库/检索页的站内返回地址，避免开放重定向。"""
    value = (raw or "").strip()
    if not value or value.startswith("//"):
        return ""
    if any(ch in value for ch in ("\\", "\r", "\n")):
        return ""
    if value.startswith(("/docs/", "/search/")):
        return value
    return ""


def _tab_key(request) -> str:
    """标签页标识：优先前端 sessionStorage 生成的 tab，其次退回会话键。

    旧页面不传 tab 时，同一浏览器会话仍退化为原来的「一会话一把锁」，
    但新页面会按标签页各占一行，关闭/保存一个标签页不会误删另一个。
    """
    raw = (
        request.GET.get("tab")
        or request.POST.get("tabKey")
        or request.headers.get("X-OA-Tab")
        or ""
    ).strip()
    if not raw:
        raw = request.session.session_key or "default"
    raw = _TAB_RE.sub("", raw)[:64]
    return raw or "default"

def docs_new_check(request):
    """新稿件轻量轮询：返回 since 之后的新稿件数、当前最大 ID 与最新一篇摘要。"""
    user = request.user
    if not getattr(user, "is_authenticated", False):
        return JsonResponse({"ok": False}, status=401)
    since = max(0, to_int(request.GET.get("since"), 0))
    if not _rbac.has_perm(user, "docs.edit.any"):
        return JsonResponse({"ok": True, "cnt": 0, "maxId": since})
    max_id = Doc.objects.order_by("-id").values_list("id", flat=True).first() or 0
    count = Doc.objects.filter(id__gt=since).count() if max_id > since else 0
    latest = None
    if count:
        latest_row = (
            Doc.objects.filter(id__gt=since)
            .order_by("-id")
            .values("id", "title", "submitted_at", "reporter__username")
            .first()
        )
        if latest_row:
            latest = {
                "id": latest_row["id"],
                "title": latest_row["title"] or "未命名稿件",
                "reporter": latest_row["reporter__username"] or "未知记者",
                "time": _fmt_datetime(latest_row["submitted_at"]),
            }
    return JsonResponse(
        {"ok": True, "cnt": count, "maxId": max_id, "latest": latest}
    )

def _active_locks(doc_id: int, user_id: int) -> list[dict]:
    now = datetime.now()
    rows = (
        DocEditTabLock.objects.filter(
            doc_id=doc_id, hb_time__gte=now - timedelta(seconds=90)
        )
        .exclude(user_id=user_id)
        .values("user_id", "user_name")
        .annotate(last_hb=Max("hb_time"))
        .order_by("user_id")
    )
    return [
        {
            "name": row["user_name"] or "未知用户",
            "secs": max(0, int((now - row["last_hb"]).total_seconds())) if row["last_hb"] else 0,
        }
        for row in rows
    ]

def _doc_version_state(doc_id: int) -> dict | None:
    """供编辑页心跳比对的稿件版本信息（不含正文，避免大字段传输）。"""
    row = (
        Doc.objects.filter(pk=doc_id)
        .values("ver", "row_ver", "modifier_id", "modtime")
        .first()
    )
    if row is None:
        return None
    rev = (
        DocRevision.objects.filter(doc_id=doc_id)
        .order_by("-id")
        .values("editor_name", "edit_time")
        .first()
    )
    changed_by = ""
    changed_at = None
    modtime = row.get("modtime")
    rev_time = rev.get("edit_time") if rev else None
    if rev_time and (not modtime or rev_time >= modtime):
        changed_by = rev.get("editor_name") or ""
        changed_at = rev_time
    elif modtime:
        changed_at = modtime
        if row.get("modifier_id"):
            changed_by = (
                OAUser.objects.filter(pk=row["modifier_id"])
                .values_list("username", flat=True)
                .first()
                or ""
            )
    return {
        "id": doc_id,
        "ver": to_int(row.get("ver"), 0),
        "row_ver": to_int(row.get("row_ver"), 0),
        "changed_by": changed_by,
        "changed_at": _fmt_datetime(changed_at),
    }


def doc_edit_lock(request, doc_id: int):
    """编辑软锁心跳：登记/释放锁，同时下发稿件最新版本供其他阅读页感知更新。"""
    user = request.user
    if not getattr(user, "is_authenticated", False):
        return JsonResponse({"ok": False}, status=401)
    act = (request.GET.get("act") or "").strip()
    doc = Doc.objects.filter(pk=doc_id).first()
    if act not in ("hb", "release") or doc is None:
        return JsonResponse({"ok": False}, status=400)
    if not _own_ok(user, doc):
        return JsonResponse({"ok": False, "msg": "只读账号不能登记编辑锁"}, status=403)

    now = datetime.now()
    tab_key = _tab_key(request)
    stale_before = now - timedelta(minutes=10)
    with transaction.atomic():
        DocEditTabLock.objects.filter(hb_time__lt=stale_before).delete()
        if act == "release":
            # 只释放当前标签页；同一用户其他标签页的锁保留。
            DocEditTabLock.objects.filter(
                doc_id=doc_id, user_id=user.id, tab_key=tab_key
            ).delete()
        else:
            DocEditTabLock.objects.update_or_create(
                doc_id=doc_id,
                user_id=user.id,
                tab_key=tab_key,
                defaults={"user_name": user.username or "", "hb_time": now},
            )

    others = [] if act == "release" else _active_locks(doc_id, user.id)
    payload = {"ok": True, "others": others}
    doc_state = _doc_version_state(doc_id)
    if doc_state is not None:
        payload["doc"] = doc_state
    return JsonResponse(payload, json_dumps_params={"ensure_ascii": False})

def _own_ok(user, doc) -> bool:
    """能否改这份稿件：判定逻辑在 `core.scope.can_edit`（列表按钮共用同一口径）。"""
    from core import scope as doc_scope

    return doc_scope.can_edit(user, doc)

def _render_rev_diff(diff_text: str | None) -> str:
    """旧站 RenderRevDiff 的等价实现：纯文本操作序列 → 转义后的 del/ins。"""
    text = diff_text or ""
    if not text.strip():
        return ""
    parts = []
    for segment in text.split("\x1e"):
        if not segment or "\x1f" not in segment:
            continue
        kind = segment[0]
        chunk = escape(segment[2:])
        if kind == "D":
            parts.append(f"<del>{chunk}</del>")
        elif kind == "I":
            parts.append(f"<ins>{chunk}</ins>")
        elif kind == "T":
            parts.append(f'<span class="rev-note">{chunk}</span>')
        else:
            parts.append(chunk)
    return "".join(parts)

def _fmt_short_dt(value) -> str:
    return value.strftime("%m-%d %H:%M") if value else ""


def _render_rev_excerpt(
    diff_text: str | None,
    context: int = 16,
    max_changes: int = 5,
    max_chunk: int = 90,
) -> tuple[str, bool]:
    """生成只保留改动与少量上下文的紧凑差异摘要。

    返回 (html, 是否存在可继续展开的完整差异)。完整正文差异仍保留在
    DocRevision.diff_html，由独立页面按需放进 details 中查看。
    """
    segments: list[tuple[str, str]] = []
    for seg in (diff_text or "").split("\x1e"):
        if not seg:
            continue
        if "\x1f" in seg:
            segments.append((seg[0], seg[2:]))
        else:
            segments.append(("E", seg))
    if not segments:
        return "", False

    blocks: list[tuple[int, int]] = []
    idx = 0
    while idx < len(segments):
        if segments[idx][0] == "E":
            idx += 1
            continue
        start = idx
        while idx + 1 < len(segments) and segments[idx + 1][0] != "E":
            idx += 1
        blocks.append((start, idx))
        idx += 1
    if not blocks:
        return "", False

    truncated = False
    trimmed = False
    parts: list[str] = []
    for block_idx, (start, end) in enumerate(blocks):
        if block_idx >= max_changes:
            truncated = True
            break
        prev_ctx = ""
        if start > 0 and segments[start - 1][0] == "E":
            raw_prev = segments[start - 1][1]
            prev_ctx = raw_prev[-context:]
            if len(raw_prev) > context:
                prev_ctx = "…" + prev_ctx
                trimmed = True
        next_ctx = ""
        if end + 1 < len(segments) and segments[end + 1][0] == "E":
            raw_next = segments[end + 1][1]
            next_ctx = raw_next[:context]
            if len(raw_next) > context:
                next_ctx = next_ctx + "…"
                trimmed = True
        rendered_changes = []
        for kind, chunk in segments[start:end + 1]:
            text = chunk
            if len(text) > max_chunk:
                text = text[:max_chunk]
                truncated = True
            escaped = escape(text)
            if kind == "D":
                rendered_changes.append(f"<del>{escaped}</del>")
            elif kind == "I":
                rendered_changes.append(f"<ins>{escaped}</ins>")
            elif kind == "T":
                rendered_changes.append(f'<span class="rev-note">{escaped}</span>')
            else:
                rendered_changes.append(escaped)
        parts.append(escape(prev_ctx) + "".join(rendered_changes) + escape(next_ctx))

    html = '<span class="rev-excerpt-sep" aria-hidden="true"> ⋯ </span>'.join(parts)
    if truncated:
        html += ' <span class="rev-excerpt-more">…（还有更多改动）</span>'
    return html, bool(truncated or trimmed)


def _diff_stats(diff_text: str | None) -> tuple[int, int]:
    """统计修订差异中新增/删除的正文字符数，供时间线摘要使用。"""
    added = removed = 0
    for segment in (diff_text or "").split("\x1e"):
        if "\x1f" not in segment:
            continue
        kind, chunk = segment[0], segment[2:]
        if kind == "I":
            added += len(chunk)
        elif kind == "D":
            removed += len(chunk)
    return added, removed


def _edit_highlight_payload(
    item: dict | None,
    *,
    max_changes: int = 400,
    max_snippet_chars: int = 120,
    max_snippet_total: int = 40000,
) -> dict | None:
    """把修订的纯文本操作串换算成当前正文偏移，供编辑页正文高亮。

    changes 以当前正文（E+I）为坐标系：I 段给出 [s, e) 新增区间，D 段给出
    删除发生的位置 p。只保留有限片段，避免一次大改稿把页面数据撑大。
    """
    if not item:
        return None
    raw = item.get("diff_text") or ""
    if not raw.strip():
        return None
    offset = 0
    changes: list[dict] = []
    added = removed = 0
    snippet_total = 0
    for segment in raw.split("\x1e"):
        if not segment:
            continue
        if "\x1f" in segment:
            kind, chunk = segment[0], segment[2:]
        else:
            kind, chunk = "E", segment
        if not chunk:
            continue
        if kind == "E":
            offset += len(chunk)
        elif kind == "I":
            added += len(chunk)
            if len(changes) < max_changes and snippet_total < max_snippet_total:
                snippet = chunk[:max_snippet_chars]
                changes.append({
                    "t": "i",
                    "s": offset,
                    "e": offset + len(chunk),
                    "x": snippet,
                })
                snippet_total += len(snippet)
            offset += len(chunk)
        elif kind == "D":
            removed += len(chunk)
            if len(changes) < max_changes and snippet_total < max_snippet_total:
                changes.append({"t": "d", "p": offset})
    if not added and not removed:
        return None
    return {
        "id": int(item.get("id") or 0),
        "ver": int(item.get("ver") or 0),
        "name": item.get("name") or "—",
        "time": item.get("time") or "",
        "kind_label": item.get("kind_label") or "修改",
        "added": added,
        "removed": removed,
        "changes": changes,
    }


def _user_maps():
    users = list(OAUser.objects.order_by("id").only("id", "username"))
    users_by_id = {
        u.id: {
            "label": _rbac.label_for(u),
            "editor": _rbac.has_perm(u, "docs.edit.any"),
        }
        for u in users
    }
    users_by_name: dict[str, dict] = {}
    for u in users:
        users_by_name.setdefault(u.username or "", users_by_id[u.id])
    return users, users_by_id, users_by_name


def _revision_items(
    doc_id: int,
    users_by_id: dict[int, dict],
    users_by_name: dict[str, dict],
    limit: int = 8,
    *,
    current_ver: int = 0,
    can_restore: bool = False,
):
    fields = [
        "id", "ver", "kind", "editor_id", "editor_name",
        "edit_time", "note", "diff_html",
    ]
    revisions = list(
        DocRevision.objects.filter(doc_id=doc_id)
        .annotate(
            has_snapshot=Case(
                When(Q(content__isnull=True) | Q(content=""), then=Value(False)),
                default=Value(True),
                output_field=BooleanField(),
            )
        )
        .order_by("-id")
        .only(*fields)[:limit]
    )
    kind_labels = dict(DocRevision.KIND_CHOICES)
    items = []
    for rev in revisions:
        rendered = _render_rev_diff(rev.diff_html)
        if not rendered:
            continue
        author = users_by_id.get(rev.editor_id or 0) or users_by_name.get(rev.editor_name or "") or {}
        added, removed = _diff_stats(rev.diff_html)
        excerpt_html, has_full_diff = _render_rev_excerpt(rev.diff_html)
        raw_diff = rev.diff_html or ""
        has_highlight = any(
            segment[:1] in ("D", "I")
            for segment in raw_diff.split("\x1e")
            if segment
        )
        kind = rev.kind or DocRevision.KIND_EDIT
        kind_tone = {
            DocRevision.KIND_CREATE: "info",
            DocRevision.KIND_ROLLBACK: "warning",
        }.get(kind, "secondary")
        items.append(
            {
                "id": rev.id,
                "ver": rev.ver,
                "kind": kind,
                "kind_label": kind_labels.get(kind, "修改"),
                "kind_tone": kind_tone,
                "note": rev.note or "",
                "name": rev.editor_name or "",
                "group": author.get("label", "—"),
                "editor": bool(author.get("editor")),
                "time": _fmt_datetime(rev.edit_time),
                "sort_dt": rev.edit_time,
                "added": added,
                "removed": removed,
                "excerpt_html": excerpt_html,
                "has_full_diff": has_full_diff,
                "diff_html": rendered,
                "diff_text": raw_diff,
                "has_highlight": has_highlight,
                "can_restore": bool(
                    can_restore and rev.has_snapshot
                    and int(rev.ver or 0) != int(current_ver or 0)
                ),
            }
        )
    return items

@login_required
def doc_edit(request, doc_id: int = 0):
    if not doc_id:
        denied = require_perm(request, "docs.create")
        if denied:
            return denied
    user = request.user
    is_editor = _rbac.has_perm(user, "docs.edit.any")
    doc = None
    base_ver = 0
    row_ver = 0
    title = ""
    content = ""
    doc_platform = ""
    submit_time = ""
    modder_name = ""
    modtime = ""
    reporter_uid = user.id
    reporter_name = user.username or ""
    main_uid = user.id
    bound_ids: list[int] = []
    scores: dict[int, str] = {}
    read_only = False
    next_path = _safe_next_path(request.GET.get("next"))
    back_url = next_path or reverse("docs_list")
    back_label = "返回检索" if next_path.startswith("/search/") else "返回稿件库"

    if doc_id:
        doc = get_object_or_404(Doc, pk=doc_id, deleted_at__isnull=True)
        if not _own_ok(user, doc):
            from core import scope as doc_scope

            if not doc_scope.can_read(user, doc):
                if (_rbac.has_perm(user, "search.use")
                        and not _rbac.has_perm(user, "docs.view")):
                    return redirect(reverse("doc_search") + "?denied=view")
                return redirect(reverse("docs_list") + "?denied=edit")
            if doc.deleted_at is not None:
                raise Http404
            read_only = True

        title = doc.title or ""
        # 正文按原样回填给编辑器（innerHTML），历史数据可能带脚本/事件属性，先洗一遍
        content = htmlsan.clean(doc.content or "")
        doc_platform = doc.platform_id or ""
        submit_time = _fmt_datetime(doc.submitted_at)
        modtime = doc.modtime.strftime("%Y-%m-%d") if doc.modtime else ""
        reporter_uid = doc.reporter_id or 0
        base_ver = to_int(doc.ver, 0)
        row_ver = to_int(doc.row_ver, 0)
        main_uid = reporter_uid
        reporter_name = ""

        if doc.modifier_id:
            modder_name = (
                OAUser.objects.filter(pk=doc.modifier_id).values_list("username", flat=True).first()
                or ""
            )

        for link in (
            DocReporter.objects.filter(doc_id=doc_id)
            .select_related("user")
            .order_by("user_id")
        ):
            uid = link.user_id
            name = link.user.username if link.user else ""
            bound_ids.append(uid)
            scores[uid] = "" if link.score is None else str(link.score)
            if uid == main_uid:
                reporter_name = name or reporter_name

    if not reporter_name:
        reporter_name = "未知记者"

    users, users_by_id, users_by_name = _user_maps()
    if doc_id and reporter_uid:
        resolved = next((u.username for u in users if u.id == reporter_uid), "")
        if resolved:
            reporter_name = resolved

    # 作者候选活跃度：结合热区/冷备篇数与最近投稿时间判断；
    # 当前主记者、已在稿件上的合作记者与当前登录账号始终保留。
    # 主记者统计一次查询同时得到篇数与最近投稿时间（原先拆成两次全表聚合）。
    main_stats = {
        int(row["reporter_id"]): row
        for row in (
            Doc.objects.filter(deleted_at__isnull=True, reporter_id__gt=0)
            .values("reporter_id")
            .annotate(
                last=Max("submitted_at"),
                hot=Count("id", filter=Q(pool=0)),
                cold=Count("id", filter=Q(pool=1)),
            )
        )
    }
    link_stats = {
        int(row["user"]): row
        for row in (
            DocReporter.objects.filter(doc__deleted_at__isnull=True)
            .values("user")
            .annotate(
                last=Max("doc__submitted_at"),
                hot=Count("doc", filter=Q(doc__pool=0)),
                cold=Count("doc", filter=Q(doc__pool=1)),
            )
        )
    }
    bound_set = set(bound_ids)
    now = datetime.now()
    reporter_rows = []
    for u in users:
        stat = main_stats.get(u.id, {})
        linked = link_stats.get(u.id, {})
        hot = int(stat.get("hot", 0) or 0) + int(linked.get("hot", 0) or 0)
        cold = int(stat.get("cold", 0) or 0) + int(linked.get("cold", 0) or 0)
        dates = [d for d in (stat.get("last"), linked.get("last")) if d]
        last_submit = max(dates) if dates else None
        is_main = (u.id == main_uid)
        selected = is_main or (u.id in bound_set)
        always = selected or (u.id == user.id)
        recent = bool(
            last_submit
            and (now - last_submit) <= timedelta(days=REPORTER_ACTIVE_DAYS)
        )
        active = bool(always or hot > 0 or recent)
        activity_label = ""
        if not active:
            if hot == 0 and cold > 0:
                activity_label = "稿件已冷备"
            elif last_submit:
                activity_label = "久未投稿"
            else:
                activity_label = "暂无稿件"
        reporter_rows.append({
            "id": u.id,
            "username": u.username or "",
            "group": users_by_id[u.id]["label"],
            "active": active,
            "activity_label": activity_label,
            "last_submit": last_submit.strftime("%Y-%m-%d") if last_submit else "",
            "is_main": is_main,
            "selected": selected,
        })
    reporter_rows.sort(key=lambda item: (
        0 if item["is_main"] else 1 if item["selected"] else 2 if item["active"] else 3,
        item["id"],
    ))
    active_reporter_count = sum(1 for item in reporter_rows if item["active"])
    inactive_reporter_count = len(reporter_rows) - active_reporter_count

    selected_tag_ids = list(
        DocTag.objects.filter(doc_id=doc_id).values_list("tag_id", flat=True)
    )

    tags = list(Tag.objects.order_by("id").values("id", "name", "color", "kind"))
    tag_json_parts = []
    for tag in tags:
        tag_json_parts.append(
            json.dumps(
                {
                    "id": int(tag["id"]),
                    "name": tag["name"] or "",
                    "color": _tag_color(tag["color"]),
                    "kind": int(tag["kind"] or 3),
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )

    if doc_id:
        current_platform = platform_service.platform_for_doc(doc_platform)
    else:
        current_platform = platform_service.default_platform()
    platform_options = platform_service.choices(current_code=current_platform["code"])
    rules = doc_classify.load_rules()
    classify_data = doc_classify.suggest_document(title, content, rules)
    reporter_suggestions = reporter_match.detect_reporters(
        title, content, candidates=users,
    )
    classify_data["reporters"] = reporter_suggestions
    suggested_main_id = 0
    if not read_only:
        suggested_main_id = reporter_match.pick_main_reporter(
            [int(item["id"]) for item in reporter_suggestions],
            current_main=main_uid,
            submitter_id=int(user.id),
        )
    classify_data["main_reporter"] = next(
        (item for item in reporter_suggestions if int(item["id"]) == suggested_main_id),
        None,
    )
    revision_total = DocRevision.objects.filter(doc_id=doc_id).count() if doc_id else 0
    lock_others = _active_locks(doc_id, user.id) if doc_id else []

    rep_data = {
        "users": {str(u.id): (u.username or "") for u in users},
        "init": bound_ids,
        "scores": {str(uid): score for uid, score in scores.items()},
        "main": main_uid,
        "mainName": reporter_name,
        "isEditor": is_editor,
        "detected": [int(item["id"]) for item in reporter_suggestions],
    }

    review_snapshot = review_service.load_snapshot()
    if doc_id:
        review_state = review_service.basic_state(doc, review_snapshot)
        review_steps = review_service.steps_for_doc(doc, review_snapshot, review_state)
        review_recent = review_service.history_for_doc(doc_id, limit=3)
        review_latest = review_recent[0] if review_recent else None
        review_total = DocReview.objects.filter(doc_id=doc_id).count()
        review_reject = (
            review_service.latest_rejection(doc_id)
            if review_state["status"] == 2 else None
        )
        can_review = review_service.can_act(user, doc, review_snapshot, review_state)
        can_resubmit = review_service.can_resubmit(user, doc, review_state)
        can_correct = review_service.can_correct(user)
    else:
        review_state = {
            "status": 0,
            "status_text": "未审",
            "is_multi": False,
            "stage_name": "",
            "stage_order": 0,
            "flow_name": "",
            "round": 1,
            "ver": 0,
            "approved_ver": 0,
            "stale": False,
            "stale_tip": "",
            "status_tip": "",
        }
        review_steps = []
        review_recent = []
        review_latest = None
        review_total = 0
        review_reject = None
        can_review = False
        can_resubmit = False
        can_correct = False
    history_total = review_total + revision_total
    history_latest = None
    if doc_id:
        rev_latest = (
            DocRevision.objects.filter(doc_id=doc_id).order_by("-id")
            .values("edit_time", "editor_name", "ver", "kind").first()
        )
        review_at = review_latest.get("created_at") if review_latest else None
        rev_at = rev_latest["edit_time"] if rev_latest else None
        if review_at and (not rev_at or review_at >= rev_at):
            history_latest = {
                "kind": "review",
                "label": review_latest["decision_label"],
                "tone": review_latest["decision_tone"],
                "actor": review_latest["reviewer_name"],
                "time": _fmt_short_dt(review_at),
                "full_time": review_latest["created_text"],
            }
        elif rev_at:
            rev_kind = rev_latest.get("kind") or DocRevision.KIND_EDIT
            rev_labels = dict(DocRevision.KIND_CHOICES)
            history_latest = {
                "kind": "rev",
                "label": rev_labels.get(rev_kind, "修改"),
                "tone": "warning" if rev_kind == DocRevision.KIND_ROLLBACK else "secondary",
                "actor": rev_latest["editor_name"] or "—",
                "time": _fmt_short_dt(rev_at),
                "full_time": _fmt_datetime(rev_at),
            }
    recent_revisions = []
    revision_highlights = []
    edit_highlight = None
    if doc_id:
        recent_revisions = _revision_items(
            doc_id, users_by_id, users_by_name, limit=3,
            current_ver=base_ver, can_restore=False,
        )
        for rev in recent_revisions:
            payload = _edit_highlight_payload(rev)
            if payload:
                revision_highlights.append(payload)
        edit_highlight = revision_highlights[0] if revision_highlights else None
    default_all_highlights = len(revision_highlights) > 1
    default_highlight_mode = (
        "all" if default_all_highlights
        else (str(revision_highlights[0]["id"]) if revision_highlights else "")
    )
    recent_edit_data = (
        {
            "revisions": revision_highlights,
            "default_mode": default_highlight_mode,
        }
        if revision_highlights else None
    )
    highlight_total_added = sum(int(item.get("added") or 0) for item in revision_highlights)
    highlight_total_removed = sum(int(item.get("removed") or 0) for item in revision_highlights)
    changed_chars = highlight_total_added + highlight_total_removed
    change_points = sum(len(item.get("changes") or []) for item in revision_highlights)
    doc_plain_len = len(_plain_text(content))
    large_revision_change = bool(
        revision_highlights and (
            changed_chars >= SIDEBAR_LARGE_EDIT_CHARS
            or change_points >= SIDEBAR_LARGE_EDIT_POINTS
            or (doc_plain_len and changed_chars / doc_plain_len >= SIDEBAR_LARGE_EDIT_RATIO)
        )
    )
    needs_review_attention = bool(
        review_state["status"] == 2 or can_review or can_resubmit
    )
    side_tab = (
        "records"
        if (large_revision_change or needs_review_attention)
        else "metadata"
    )
    latest_is_rev = (history_latest or {}).get("kind") == "rev"
    if recent_revisions and (large_revision_change or latest_is_rev or not review_recent):
        record_tab = "rev"
    else:
        record_tab = "review"
    can_use_rundown = _rbac.has_perm(user, "rundown.use")
    can_edit_rundown = _rbac.has_perm(user, "rundown.edit")
    doc_rundowns = []
    if doc_id and can_use_rundown:
        from core import columns as column_service

        links = list(
            RundownItem.objects.filter(doc_id=doc_id)
            .select_related("rundown", "rundown__column")
            .order_by("-rundown__rdate", "-rundown_id", "sortno", "id")
        )
        for link in links:
            rd = link.rundown
            doc_rundowns.append(
                {
                    "id": rd.id,
                    "item_id": link.id,
                    "rdate": rd.rdate.strftime("%Y-%m-%d") if rd.rdate else "",
                    "title": rd.title or "未命名节目单",
                    "colname": column_service.rundown_column_name(rd),
                    "replay": bool(link.replay_of_id),
                    "pos": int(link.sortno or 0),
                    "url": reverse("rd_edit", args=[rd.id]) if can_edit_rundown else "",
                }
            )
    doc_rundown_ids = [item["id"] for item in doc_rundowns]
    replay_targets = []
    if can_edit_rundown and doc_id:
        from core import columns as column_service

        replay_targets = [
            {
                "id": other.id,
                "label": "%s %s%s" % (
                    other.rdate.strftime("%m-%d") if other.rdate else "",
                    other.title or "未命名节目单",
                    "（%s）" % column_service.rundown_column_name(other)
                    if column_service.rundown_column_name(other) else "",
                ),
            }
            for other in Rundown.objects.select_related("column")
            .order_by("-rdate", "-id")[:80]
        ]
    review_err_code = (request.GET.get("review_err") or "").strip()
    review_err_msg = review_service.ERROR_MESSAGES.get(review_err_code, "")
    review_ok_code = (request.GET.get("review_ok") or "").strip()
    review_ok_msg = review_service.SUCCESS_MESSAGES.get(review_ok_code, "")

    return render(
        request,
        "docs/form.html",
        {
            "doc_id": doc_id,
            "is_new": doc_id == 0,
            "read_only": read_only,
            "next_path": next_path,
            "back_url": back_url,
            "back_label": back_label,
            "title": title,
            "content": content,
            "doc_type": doc_platform or current_platform["code"],
            "status": review_state["status"],
            "status_text": review_state["status_text"],
            "status_tip": review_state["status_tip"],
            "review_stale": review_state["stale"],
            "review_stale_tip": review_state["stale_tip"],
            "review_approved_ver": review_state["approved_ver"],
            "review_ver": review_state["ver"],
            "review_round": review_state["round"],
            "review_stage_name": review_state["stage_name"],
            "review_flow_name": review_state["flow_name"],
            "review_is_multi": review_state["is_multi"],
            "review_steps": review_steps,
            "review_latest": review_latest,
            "review_recent": review_recent,
            "review_reject": review_reject,
            "recent_revisions": recent_revisions,
            "revision_highlights": revision_highlights,
            "edit_highlight": edit_highlight,
            "recent_edit_data": recent_edit_data,
            "default_all_highlights": default_all_highlights,
            "default_highlight_mode": default_highlight_mode,
            "highlight_total_added": highlight_total_added,
            "highlight_total_removed": highlight_total_removed,
            "record_tab": record_tab,
            "side_tab": side_tab,
            "large_revision_change": large_revision_change,
            "can_review": can_review,
            "can_resubmit": can_resubmit,
            "can_correct": can_correct,
            "can_correct_review": review_service.can_correct(request.user),
            "review_err_msg": review_err_msg,
            "review_ok_msg": review_ok_msg,
            "dialog_next": request.get_full_path(),
            "history_total": history_total,
            "history_latest": history_latest,
            "review_total": review_total,
            "can_use_rundown": can_use_rundown,
            "can_edit_rundown": can_edit_rundown,
            "doc_rundowns": doc_rundowns,
            "doc_rundown_ids": doc_rundown_ids,
            "replay_targets": replay_targets,
            "review_reject_presets": review_service.reject_presets(),
            "next_url": request.get_full_path(),
            "submit_time": submit_time,
            "modder_name": modder_name,
            "modtime": modtime,
            "reporter_name": reporter_name,
            "main_uid": main_uid,
            "base_ver": base_ver,
            "row_ver": row_ver,
            "is_editor": is_editor,
            "odf_available": office_pdf.available(),
            "rep_data": rep_data,
            "rep_init_csv": ",".join(str(x) for x in bound_ids),
            "bound_ids": bound_ids,
            "reporter_users": reporter_rows,
            "active_reporter_count": active_reporter_count,
            "inactive_reporter_count": inactive_reporter_count,
            "tag_json": ",".join(tag_json_parts),
            "tag_sel_csv": ",".join(str(x) for x in selected_tag_ids),
            "platform_options": platform_options,
            "doc_platform_code": current_platform["code"],
            "classify_data": classify_data,
            "revision_total": revision_total,
            "lock_others": lock_others,
        },
    )

def _can_rollback(user, doc) -> bool:
    """能否把稿件正文回滚到历史版本：编辑者或审稿人可用。"""
    if not getattr(user, "is_authenticated", False):
        return False
    from core import scope as doc_scope

    if doc_scope.can_edit(user, doc):
        return True
    return bool(
        _rbac.has_perm(user, "docs.review") and doc_scope.can_read(user, doc)
    )


def rollback_to_revision(doc_id: int, rev_id: int, user, reason: str = "") -> dict:
    """把正文回滚到某条修改记录的正文快照，并生成一个新的版本记录。

    不做历史覆写：回滚本身作为新版本（ver+1）追加到 ``DocRevision``，
    原版本链保持完整，可继续回滚或从记录页追溯。只恢复正文，不改标题等
    元数据；审后改稿提醒由既有 ver/review_approved_ver 机制自动触发。
    """
    clean_reason = " ".join((reason or "").split())[:200]
    with transaction.atomic():
        doc = (
            Doc.objects.select_for_update()
            .filter(pk=doc_id, deleted_at__isnull=True)
            .first()
        )
        if doc is None:
            raise review_service.ReviewError("not_found")
        if not _can_rollback(user, doc):
            raise review_service.ReviewError("rollback_perm")
        target = DocRevision.objects.filter(pk=rev_id, doc_id=doc_id).first()
        if target is None or not (target.content or "").strip():
            raise review_service.ReviewError("rollback_target")
        old_content = doc.content or ""
        new_content = htmlsan.clean(target.content or "")
        if _plain_text(old_content) == _plain_text(new_content):
            raise review_service.ReviewError("rollback_same")
        now = datetime.now()
        old_ver = to_int(doc.ver, 1) or 1
        new_ver = old_ver + 1
        note = "回滚至 v%d" % int(target.ver or 0)
        if clean_reason:
            note += "：" + clean_reason
        note = note[:255]
        diff = _fallback_rev_diff(old_content, new_content)
        if not _rev_diff_has_text_change(diff):
            diff = _rev_note(note)
        Doc.objects.filter(pk=doc_id).update(
            content=new_content,
            ver=new_ver,
            row_ver=F("row_ver") + 1,
            modifier_id=user.id,
            modtime=now,
        )
        revision = DocRevision.objects.create(
            doc_id=doc_id,
            ver=new_ver,
            editor_id=user.id,
            editor_name=(getattr(user, "username", "") or "")[:20],
            edit_time=now,
            diff_html=diff,
            content=new_content,
            kind=DocRevision.KIND_ROLLBACK,
            note=note,
        )
    return {
        "revision": revision,
        "ver": new_ver,
        "from_ver": int(target.ver or 0),
    }


@login_required
@require_POST
def doc_rollback(request, doc_id: int):
    """历史版本页的回滚动作：回滚正文到指定版本并生成新版本。"""
    denied = require_perm(request, "docs.view", denied_url="/docs/?denied=view")
    if denied:
        return denied
    get_object_or_404(Doc, pk=doc_id, deleted_at__isnull=True)
    rev_id = to_int(request.POST.get("rev_id"), 0)
    try:
        result = rollback_to_revision(
            doc_id, rev_id, request.user, request.POST.get("reason") or "",
        )
    except review_service.ReviewError as exc:
        return redirect(
            reverse("docs_history", args=[doc_id])
            + "?" + urlencode({"tab": "rev", "review_err": exc.code})
        )
    return redirect(
        reverse("docs_history", args=[doc_id])
        + "?" + urlencode({
            "tab": "rev",
            "review_ok": "rollback",
            "rolled_ver": result["ver"],
        })
    )


@login_required
def doc_history(request, doc_id: int):
    """稿件记录独立页：审核与修改记录按时间合并为时间线，可按分类切换。"""
    doc = get_object_or_404(Doc, pk=doc_id)
    from core import scope as doc_scope
    if not doc_scope.can_read(request.user, doc):
        if (_rbac.has_perm(request.user, "search.use")
                and not _rbac.has_perm(request.user, "docs.view")):
            return redirect(reverse("doc_search") + "?denied=view")
        return redirect(reverse("docs_list") + "?denied=view")
    if doc.deleted_at is not None:
        raise Http404
    can_edit = _own_ok(request.user, doc)
    next_path = _safe_next_path(request.GET.get("next"))
    edit_url = reverse("docs_edit", args=[doc_id])
    if next_path:
        edit_url += "?" + urlencode({"next": next_path})

    tab = (request.GET.get("tab") or "all").strip()
    if tab not in ("all", "review", "rev"):
        tab = "all"

    _, users_by_id, users_by_name = _user_maps()
    review_limit = 50
    revision_limit = 50
    current_ver = to_int(doc.ver, 0)
    can_rollback = _can_rollback(request.user, doc)
    reviews = review_service.history_for_doc(doc_id, limit=review_limit)
    revisions = _revision_items(
        doc_id, users_by_id, users_by_name, limit=revision_limit,
        current_ver=current_ver, can_restore=can_rollback,
    )
    review_total = DocReview.objects.filter(doc_id=doc_id).count()
    revision_total = DocRevision.objects.filter(doc_id=doc_id).count()
    history_total = review_total + revision_total
    review_err_code = (request.GET.get("review_err") or "").strip()
    review_err_msg = review_service.ERROR_MESSAGES.get(review_err_code, "")
    review_ok_code = (request.GET.get("review_ok") or "").strip()
    review_ok_msg = review_service.SUCCESS_MESSAGES.get(review_ok_code, "")
    if review_ok_code == "rollback":
        rolled_ver = to_int(request.GET.get("rolled_ver"), 0)
        if rolled_ver:
            review_ok_msg = "稿件正文已回滚并生成新版本 v%d。" % rolled_ver

    timeline = []
    for item in reviews:
        timeline.append({
            "kind": "review",
            "at": item.get("created_at"),
            "order": item.get("id") or 0,
            "review": item,
        })
    for item in revisions:
        timeline.append({
            "kind": "rev",
            "at": item.get("sort_dt"),
            "order": item.get("id") or 0,
            "rev": item,
        })
    timeline.sort(
        key=lambda entry: (entry["at"] or datetime.min, entry["order"] or 0),
        reverse=True,
    )

    if tab == "review":
        timeline = [entry for entry in timeline if entry["kind"] == "review"]
        tab_total = review_total
        limited = review_total > len(reviews)
    elif tab == "rev":
        timeline = [entry for entry in timeline if entry["kind"] == "rev"]
        tab_total = revision_total
        limited = revision_total > len(revisions)
    else:
        tab_total = history_total
        limited = review_total > len(reviews) or revision_total > len(revisions)

    return render(
        request,
        "docs/history.html",
        {
            "doc_id": doc_id,
            "title": doc.title or "",
            "base_ver": current_ver,
            "tab": tab,
            "timeline": timeline,
            "review_total": review_total,
            "revision_total": revision_total,
            "history_total": history_total,
            "tab_total": tab_total,
            "limited": limited,
            "can_edit": can_edit,
            "can_correct_review": review_service.can_correct(request.user),
            "can_rollback": can_rollback,
            "review_err_msg": review_err_msg,
            "review_ok_msg": review_ok_msg,
            "dialog_next": request.get_full_path(),
            "next_path": next_path,
            "back_url": edit_url,
            "back_label": "返回编辑" if can_edit else "返回查看",
        },
    )


def _rev_diff_has_text_change(diff_text: str) -> bool:
    for segment in diff_text.split("\x1e"):
        if segment[:1] in ("D", "I", "T"):
            return True
    return False


def _plain_text(fragment: str | None) -> str:
    """去标签取纯文本（服务端兜底比对用）。"""
    text = re.sub(r"<[^>]+>", " ", fragment or "")
    text = html_lib.unescape(text)
    return re.sub(r"[\s\u00a0]+", " ", text).strip()


def _fallback_rev_diff(old_html: str | None, new_html: str | None) -> str:
    """客户端未提供 RevDiff 时的服务端兜底差异（字符级 opcode → 本站格式）。

    避免“JS 关闭 / 直接 POST / 旧入口”的保存变成无痕修改；超长正文不逐字比对
    （O(n²) 风险），由调用方补一条说明，修订行仍保留内容快照。
    """
    old, new = _plain_text(old_html), _plain_text(new_html)
    if old == new:
        return ""
    if len(old) > 4000 or len(new) > 4000:
        return ""
    segments = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            segments.append("E\x1f" + old[i1:i2])
        else:
            if i2 > i1:
                segments.append("D\x1f" + old[i1:i2])
            if j2 > j1:
                segments.append("I\x1f" + new[j1:j2])
    return "\x1e".join(seg for seg in segments if len(seg) > 2)


def _rev_note(text: str) -> str:
    """元数据变更说明段（T 型）：标题/日期/平台/状态的变化也能进修改记录。"""
    clean = (text or "").replace("\x1e", " ").replace("\x1f", " ").strip()
    return ("T\x1f" + clean) if clean else ""


def _filter_tag_ids(raw_values: list[str]) -> list[int]:
    ids: list[int] = []
    for raw in raw_values:
        for chunk in (raw or "").split(","):
            number = to_int(chunk, 0)
            if number > 0 and number not in ids:
                ids.append(number)
    if not ids:
        return []
    kind_map = dict(Tag.objects.filter(id__in=ids).values_list("id", "kind"))
    selected: list[int] = []
    type_done = False
    for tag_id in ids:
        kind = kind_map.get(tag_id)
        if kind is None or to_int(kind, 3) == 1:
            continue
        if to_int(kind, 3) == 2:
            if not type_done:
                selected.append(tag_id)
                type_done = True
        else:
            selected.append(tag_id)
    return selected

def _sync_reporters(doc_id: int, rep_list_raw: str, main_uid: int, *, create: bool = False) -> None:
    """同步稿件-记者绑定。

    旧站注释声明「repListCur 为空＝未提供绑定信息，不清空既有绑定」，
    但其实现会在空清单时只保留主记者、删掉全部合作记者（遗留缺陷）。
    这里按注释本意实现：更新时清单为空直接跳过；新建时至少绑定主记者。
    """
    raw = (rep_list_raw or "").strip()
    if not raw and not create:
        return

    keep: set[int] = set()
    for chunk in raw.split(","):
        uid = to_int(chunk, 0)
        if uid > 0:
            keep.add(uid)
    if user_exists(main_uid):
        keep.add(main_uid)
    if not keep:
        return

    existing_users = set(OAUser.objects.filter(id__in=keep).values_list("id", flat=True))
    keep &= existing_users
    if not keep:
        return

    stale = set(
        DocReporter.objects.filter(doc_id=doc_id).values_list("user_id", flat=True)
    ) - keep
    if stale:
        DocReporter.objects.filter(doc_id=doc_id, user_id__in=stale).delete()
    DocReporter.objects.bulk_create(
        [DocReporter(doc_id=doc_id, user_id=uid, score=None) for uid in sorted(keep)],
        ignore_conflicts=True,
    )
    current_main = Doc.objects.filter(pk=doc_id).values_list("reporter_id", flat=True).first()
    if not current_main:
        Doc.objects.filter(pk=doc_id).update(reporter_id=min(keep))

def _posted_state(request) -> dict:
    tag_values = request.POST.getlist("tagid") or [request.POST.get("tagid", "")]
    return {
        "title": request.POST.get("DocTitle", ""),
        "content": request.POST.get("EditorContent", ""),
        "doctype": request.POST.get("doctype", ""),
        "status": request.POST.get("status", ""),
        "rep_list_cur": request.POST.get("repListCur", ""),
        "main_reporter": request.POST.get("mainReporter", ""),
        "tag_csv": ",".join(tag_values),
    }

def _conflict_page(request, doc_id: int, current: dict, my_state: dict):
    current_title = current.get("title") or ""
    my_title = my_state.get("title") or ""
    current_content = htmlsan.clean(current.get("content") or "")
    my_content = htmlsan.clean(my_state.get("content") or "")
    return render(
        request,
        "docs/conflict.html",
        {
            "doc_id": doc_id,
            "current": current,
            "my": my_state,
            "title_changed": current_title != my_title,
            "content_changed": current_content != my_content,
        },
    )

def _message_page(request, message: str, doc_id: int = 0, danger: bool = True, status: int = 200):
    return render(
        request,
        "docs/message.html",
        {"message": message, "doc_id": doc_id, "danger": danger},
        status=status,
    )

@login_required
def docs_classify_preview(request):
    """编辑页草稿归类预览：按当前标题/正文计算建议，不写库。"""
    if request.method != "POST":
        return JsonResponse({"ok": False, "msg": "仅支持 POST"}, status=405)
    form = DocClassifyPreviewForm(request.POST)
    if not form.is_valid():
        return JsonResponse(
            {"ok": False, "msg": form.first_error or "请求参数不完整"},
            status=400,
        )
    title = form.cleaned_data["title"]
    content = form.cleaned_data["content"]
    rules = doc_classify.load_rules()
    suggestions = doc_classify.suggest_document(title, content, rules)
    reporter_rows = reporter_match.detect_reporters(title, content)
    suggestions["reporters"] = reporter_rows
    current_main = int(form.cleaned_data.get("main") or 0) or int(request.user.id)
    suggested_main_id = reporter_match.pick_main_reporter(
        [int(item["id"]) for item in reporter_rows],
        current_main=current_main,
        submitter_id=int(request.user.id),
    )
    suggestions["main_reporter"] = next(
        (item for item in reporter_rows if int(item["id"]) == suggested_main_id),
        None,
    )
    return JsonResponse(
        {"ok": True, "suggestions": suggestions},
        json_dumps_params={"ensure_ascii": False},
    )


@require_POST
@login_required
def doc_save(request, doc_id: int = 0):
    if not doc_id:
        denied = require_perm(request, "docs.create")
        if denied:
            return denied
    user = request.user
    is_editor = _rbac.has_perm(user, "docs.edit.any")
    form = DocSaveForm(request.POST)
    if not form.is_valid():
        return _message_page(
            request, form.first_error or "保存失败：请求参数不完整", doc_id, status=400,
        )
    data = form.cleaned_data
    title = data["DocTitle"]
    # 入库前统一清洗：正文来自富文本编辑器，但请求可被构造（存储型 XSS 防线）
    content = data["EditorContent"]
    doctype_raw = data["doctype"]
    if doctype_raw == "":
        doc_platform = None
    else:
        chosen_platform = platform_service.resolve_platform(doctype_raw)
        doc_platform = chosen_platform["code"] if chosen_platform else None
    # 旧表单仍可能带 status 字段，但审核状态只允许通过审核动作修改；
    # 保存稿件不再改 status（终审通过后改稿保持通过状态，由审后改稿提醒兜底）。
    base_ver = data["baseVer"]
    row_ver = data["rowVer"]
    force_ver = data["forceVer"]
    rev_diff = data["RevDiff"]
    rep_list_cur = data["repListCur"]
    main_raw = data["mainReporter"]
    main_reporter = main_raw if is_editor and main_raw > 0 and user_exists(main_raw) else 0
    main_touched = str(data.get("mainReporterTouched") or "").strip() == "1"
    tag_ids = _filter_tag_ids(data["tagid"])
    existing_platform = (
        Doc.objects.filter(pk=doc_id).values_list("platform_id", flat=True).first()
        if doc_id else None
    )

    # 保存时按已启用的「自动补齐」规则补齐空缺分类；不覆盖编辑已选值。
    default_platform = platform_service.default_code()
    auto_rules = [rule for rule in doc_classify.load_rules() if rule.auto_fill]
    auto_sug = doc_classify.suggest_document(title, content, auto_rules)
    doctype_touched = data["doctypeTouched"]
    if doc_id == 0:
        if not doctype_touched and auto_sug["platform"]:
            doc_platform = auto_sug["platform"]["code"]
        elif doc_platform is None:
            doc_platform = default_platform
    elif (
        not doctype_touched
        and auto_sug["platform"]
        and (existing_platform or default_platform) == default_platform
    ):
        # 仅在稿件仍为默认平台时由规则推导新平台
        doc_platform = auto_sug["platform"]["code"]

    if auto_sug["type"] or auto_sug["columns"]:
        suggestion_ids = (
            ([int(auto_sug["type"]["tag_id"])] if auto_sug["type"] else [])
            + [int(item["tag_id"]) for item in auto_sug["columns"]]
        )
        kind_map = dict(
            Tag.objects.filter(id__in=set(tag_ids + suggestion_ids))
            .values_list("id", "kind")
        )
        tag_kinds = {tag_id: to_int(kind_map.get(tag_id), 0) for tag_id in tag_ids}
        has_type = any(kind == 2 for kind in tag_kinds.values())
        if auto_sug["type"] and not has_type:
            suggested_type = int(auto_sug["type"]["tag_id"])
            if to_int(kind_map.get(suggested_type), 0) == 2 and suggested_type not in tag_ids:
                tag_ids.append(suggested_type)
                tag_kinds[suggested_type] = 2
        for item in auto_sug["columns"]:
            suggested_col = int(item["tag_id"])
            if to_int(kind_map.get(suggested_col), 0) == 3 and suggested_col not in tag_ids:
                tag_ids.append(suggested_col)

    if not title:
        return redirect(
            reverse("docs_edit", args=[doc_id]) if doc_id else reverse("docs_new")
        )

    # 署名智能识别：自动把标题/正文中出现的已注册用户名挂为合作记者；
    # 编辑页显式移除过的识别结果通过 repAutoIgnore 传给本次保存，避免反复补回。
    rep_ignore_ids = set(reporter_match.parse_ids(data.get("repAutoIgnore", "")))
    detected_reporters = reporter_match.detect_reporters(title, content)
    auto_rep_ids = [
        int(item["id"]) for item in detected_reporters
        if int(item["id"]) not in rep_ignore_ids
    ]
    auto_bind_ids = list(auto_rep_ids)
    if rep_list_cur.strip():
        rep_list_cur = reporter_match.merge_rep_list(rep_list_cur, auto_rep_ids)
        auto_bind_ids = []

    if doc_id:
        doc = get_object_or_404(Doc, pk=doc_id, deleted_at__isnull=True)
        if not _own_ok(user, doc):
            return _message_page(
                request,
                "无权限修改该稿件：仅可编辑本人参与或上稿的稿件",
                doc_id,
                danger=False,
                status=403,
            )
        current_main_before = main_reporter if main_reporter > 0 else to_int(doc.reporter_id, 0)
    else:
        current_main_before = main_reporter if main_reporter > 0 else int(user.id)
    auto_main_uid = reporter_match.pick_main_reporter(
        [int(item["id"]) for item in detected_reporters],
        current_main=current_main_before,
        submitter_id=int(user.id),
        ignore_ids=rep_ignore_ids,
        touched=main_touched,
    )
    if auto_main_uid:
        # 自动改派主记者说明登录账号不在署名中：不把登录账号转为/保留为合作记者。
        rep_list_cur = reporter_match.remove_rep_id(rep_list_cur, int(user.id))

    # —— 乐观锁冲突预检（正文版 + 行版本）——
    if doc_id:
        current_ver = to_int(doc.ver, 0)
        current_row_ver = to_int(doc.row_ver, 0)
        # 兼容尚未提交 rowVer 的旧页面：先用 baseVer 作为行版本；若行版本已因
        # 元数据变更而前进，会自然进入冲突页，不会静默覆盖。
        effective_row_ver = row_ver or base_ver
        current_state = {
            "title": doc.title or "",
            "content": htmlsan.clean(doc.content or ""),
            "ver": current_ver,
            "row_ver": current_row_ver,
        }
        if force_ver > 0 and current_ver != force_ver:
            return _conflict_page(request, doc_id, current_state, _posted_state(request))
        if force_ver <= 0:
            if effective_row_ver <= 0 or current_row_ver != effective_row_ver:
                return _conflict_page(request, doc_id, current_state, _posted_state(request))
            row_ver = effective_row_ver
        else:
            base_ver = current_ver
            row_ver = current_row_ver

    updated = True
    write_doc_id = doc_id
    try:
        with transaction.atomic():
            if doc_id:
                # 行锁内重新读取：预检与写入之间可能有其他保存，必须二次校验。
                old_row = (
                    Doc.objects.select_for_update()
                    .filter(pk=doc_id, deleted_at__isnull=True)
                    .values("content", "ver", "row_ver")
                    .first()
                    or {}
                )
                old_ver = to_int(old_row.get("ver"), 0)
                old_row_ver = to_int(old_row.get("row_ver"), 0)
                if row_ver <= 0 or old_row_ver != row_ver:
                    updated = False
                else:
                    # 是否变化以纯文本为准：加粗/改色/换行等格式调整不算内容修改
                    content_changed = _plain_text(old_row.get("content")) != _plain_text(content)
                    updates = {
                        "title": title,
                        "content": content,
                        "modifier_id": user.id,
                        "modtime": datetime.now(),
                    }
                    if auto_main_uid:
                        updates["reporter_id"] = auto_main_uid
                    elif main_reporter:
                        updates["reporter_id"] = main_reporter
                    if doc_platform is not None:
                        updates["platform_id"] = doc_platform
                    # 行版本随任何持久化变化前进；正文版号仍只随正文变化。
                    updates["row_ver"] = F("row_ver") + 1
                    if content_changed:
                        updates["ver"] = F("ver") + 1
                    queryset = Doc.objects.filter(pk=doc_id, row_ver=row_ver)
                    if content_changed and base_ver > 0:
                        queryset = queryset.filter(ver=base_ver)
                    updated = queryset.update(**updates) > 0
                    if updated and content_changed:
                        # 首次产生修订链时补录旧版快照，保证旧版本也能从记录页回滚。
                        if old_ver > 0 and not DocRevision.objects.filter(
                            doc_id=doc_id, ver=old_ver
                        ).exists():
                            base_editor_id = doc.modifier_id or doc.reporter_id or user.id
                            base_editor_name = (
                                OAUser.objects.filter(pk=base_editor_id)
                                .values_list("username", flat=True).first() or ""
                            )
                            DocRevision.objects.create(
                                doc_id=doc_id,
                                ver=old_ver,
                                editor_id=base_editor_id,
                                editor_name=base_editor_name,
                                edit_time=doc.modtime or doc.submitted_at or datetime.now(),
                                diff_html=_rev_note("补录 v%d 正文快照" % old_ver),
                                content=old_row.get("content") or "",
                                kind=(
                                    DocRevision.KIND_CREATE if old_ver == 1
                                    else DocRevision.KIND_EDIT
                                ),
                                note="补录 v%d 正文快照" % old_ver,
                            )
                        diff = rev_diff
                        if not _rev_diff_has_text_change(diff):
                            diff = _fallback_rev_diff(old_row.get("content"), content)
                        if not diff:
                            # 超长正文不逐字比对：仍要留一条记录（快照在 content 列）
                            diff = _rev_note("正文已修改（内容较长，未逐字比对；本版已存快照）")
                        if diff:
                            DocRevision.objects.create(
                                doc_id=doc_id,
                                ver=old_ver + 1,
                                editor_id=user.id,
                                editor_name=user.username or "",
                                edit_time=datetime.now(),
                                diff_html=diff,
                                content=content,
                            )
                    if updated:
                        DocEditTabLock.objects.filter(
                            doc_id=doc_id,
                            user_id=user.id,
                            tab_key=_tab_key(request),
                        ).delete()
                        main_uid = auto_main_uid or main_reporter or to_int(
                            Doc.objects.filter(pk=doc_id).values_list("reporter_id", flat=True).first(),
                            0,
                        )
                        _sync_reporters(doc_id, rep_list_cur, main_uid)
                        if auto_main_uid:
                            DocReporter.objects.filter(
                                doc_id=doc_id, user_id=user.id,
                            ).delete()
                        if auto_bind_ids:
                            reporter_match.bind_reporters(doc_id, auto_bind_ids)
            else:
                # 编号纯追加（MAX+1），不填补回收站留下的空洞：见 doclist.next_doc_id
                write_doc_id = next_doc_id()

                reporter_uid = auto_main_uid or (main_reporter if main_reporter else user.id)
                create_platform = doc_platform if doc_platform is not None else default_platform
                create_flow = review_service.load_snapshot().flow_for_platform(create_platform)
                create_stage = create_flow.first_stage or review_service.synthetic_flow().first_stage
                now = datetime.now()
                create_kwargs = {
                    "id": write_doc_id,
                    "title": title,
                    "submitted_at": now,
                    "reporter_id": reporter_uid,
                    # 播出时间由串联单把控；稿件仅保留历史字段并默认跟随提交时间
                    "play_at": now,
                    "content": content,
                    "status": 0,
                    "platform_id": create_platform,
                    "review_flow_id": create_flow.id,
                    "review_stage": create_stage.sortno,
                    "review_round": 1,
                    "review_approved_ver": 0,
                    "modifier_id": user.id,
                    "modtime": now,
                }
                # 并发兜底：秒开两个窗口同时新建时可能拿到同一个 MAX+1，
                # 主键冲突就重新取号（最多 3 次），不要直接给用户 500。
                for attempt in range(3):
                    create_kwargs["id"] = write_doc_id
                    try:
                        with transaction.atomic():
                            Doc.objects.create(**create_kwargs)
                        break
                    except IntegrityError:
                        if attempt == 2:
                            raise
                        write_doc_id = next_doc_id()
                _sync_reporters(write_doc_id, rep_list_cur, reporter_uid, create=True)
                if auto_bind_ids:
                    reporter_match.bind_reporters(write_doc_id, auto_bind_ids)
                # 新稿即 v1：记录初始快照，后续修改/回滚都有可追溯的版本起点。
                DocRevision.objects.create(
                    doc_id=write_doc_id,
                    ver=1,
                    editor_id=user.id,
                    editor_name=user.username or "",
                    edit_time=now,
                    diff_html=_rev_note("新建稿件（v1 初始版本快照）"),
                    content=content,
                    kind=DocRevision.KIND_CREATE,
                    note="新建稿件",
                )

            if updated:
                DocTag.objects.filter(doc_id=write_doc_id).delete()
                if tag_ids:
                    DocTag.objects.bulk_create(
                        [DocTag(doc_id=write_doc_id, tag_id=tag_id)
                         for tag_id in tag_ids],
                        ignore_conflicts=True,
                    )
    except Exception:  # noqa: BLE001 —— 保存失败必须转成可返回的错误页
        # 用户只看到固定提示；完整异常与堆栈只进 journal（journalctl -u oa）。
        logger.exception("稿件保存失败 doc_id=%s user=%s", doc_id or write_doc_id,
                         getattr(user, "id", "?"))
        return _message_page(
            request,
            "稿件写入数据库时发生内部错误，内容尚未保存；请稍后重试或联系管理员并提供发生时间。",
            doc_id,
            status=500,
        )

    if not updated:
        current = Doc.objects.filter(pk=doc_id).values(
            "title", "content", "ver", "row_ver"
        ).first()
        return _conflict_page(
            request,
            doc_id,
            {
                "title": (current or {}).get("title") or "",
                "content": htmlsan.clean((current or {}).get("content") or ""),
                "ver": to_int((current or {}).get("ver"), 0),
                "row_ver": to_int((current or {}).get("row_ver"), 0),
            },
            _posted_state(request),
        )

    return redirect("docs_list")
