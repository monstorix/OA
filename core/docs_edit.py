"""稿件编辑：编辑页、保存、编辑锁、修订记录、冲突处理。

由原 docs_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import difflib
import html as html_lib
import json
import re

from datetime import date, datetime, time, timedelta

from django.db import IntegrityError, connection, transaction
from django.db.models import Count, F, Max, Q
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.shortcuts import redirect, render

from django.utils.html import escape
from django.views.decorators.http import require_POST

import logging

logger = logging.getLogger("oa.docs")

from core import office_pdf
from core.decorators import require_perm, role_required

from core.doclist import doc_type_of as _doc_type, next_doc_id
from core.doclist import fmt_datetime as _fmt_datetime
from core.doclist import pool_stats_by_reporter

from core.doclist import status_of as _status

from core.models import (
    Doc, DocEditTabLock, DocReporter, DocRevision, DocTag, OAUser, Tag,
)
from core.tagconfig import tag_color as _tag_color
from core.common import is_editor, to_int, user_exists
from core import doc_classify, htmlsan, platforms as platform_service
import core.common as common

_REVDIFF_CLEAN = re.compile(r"[^\t\x1e\x1f\x20-\uffff]")
_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_TAB_RE = re.compile(r"[^A-Za-z0-9_.:-]")
# 稿件活跃期：半年内有投稿、或仍有热区稿件（未进冷备池）的作者默认显示在
# 作者管理弹窗中；全部稿件已冷备且久未投稿的账号默认收起，搜索或勾选「显示全部」可查。
REPORTER_ACTIVE_DAYS = 180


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

def _today() -> str:
    return date.today().strftime("%Y-%m-%d")

def _norm_date(raw: str | None) -> str:
    """严格校验 yyyy-m-d 并规范化为零填充 yyyy-mm-dd；非法/空返回空串。"""
    text = (raw or "").strip()
    match = _DATE_RE.match(text)
    if not match:
        return ""
    year, month, day = (int(x) for x in match.groups())
    try:
        value = date(year, month, day)
    except ValueError:
        return ""
    return value.strftime("%Y-%m-%d")

def docs_new_check(request):
    """新稿件轻量轮询：返回 since 之后的新稿件数与当前最大 ID。"""
    user = request.user
    if not getattr(user, "is_authenticated", False):
        return JsonResponse({"ok": False}, status=401)
    since = max(0, to_int(request.GET.get("since"), 0))
    if not is_editor(user):
        return JsonResponse({"ok": True, "cnt": 0, "maxId": since})
    max_id = Doc.objects.order_by("-id").values_list("id", flat=True).first() or 0
    count = Doc.objects.filter(id__gt=since).count() if max_id > since else 0
    return JsonResponse({"ok": True, "cnt": count, "maxId": max_id})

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
        .values("ver", "row_ver", "modder", "modtime")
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
        if row.get("modder"):
            changed_by = (
                OAUser.objects.filter(pk=row["modder"])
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
    if act not in ("hb", "release") or not Doc.objects.filter(pk=doc_id).exists():
        return JsonResponse({"ok": False}, status=400)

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

def _revision_items(doc_id: int, users_by_id: dict[int, dict], users_by_name: dict[str, dict]):
    revisions = list(DocRevision.objects.filter(doc_id=doc_id).order_by("-id")[:8])
    items = []
    for rev in revisions:
        rendered = _render_rev_diff(rev.diff_html)
        if not rendered:
            continue
        author = users_by_id.get(rev.editor_id or 0) or users_by_name.get(rev.editor_name or "") or {}
        items.append(
            {
                "name": rev.editor_name or "",
                "group": author.get("label", "—"),
                "editor": bool(author.get("editor")),
                "time": _fmt_datetime(rev.edit_time),
                "diff_html": rendered,
            }
        )
    return items

@role_required()
def doc_edit(request, doc_id: int = 0):
    if not doc_id:
        denied = require_perm(request, "docs.create")
        if denied:
            return denied
    user = request.user
    is_editor = common.is_editor(user)
    doc = None
    base_ver = 0
    row_ver = 0
    title = ""
    content = ""
    gjdata = _today()
    doc_type = 0
    status = 0
    submit_time = ""
    modder_name = ""
    modtime = ""
    reporter_uid = user.id
    reporter_name = user.username or ""
    main_uid = user.id
    bound_ids: list[int] = []
    scores: dict[int, str] = {}

    if doc_id:
        doc = Doc.objects.filter(pk=doc_id).first()
        if doc is None:
            raise Http404
        if not _own_ok(user, doc):
            return redirect(reverse("docs_list") + "?denied=edit")

        title = doc.DocTitle or ""
        # 正文按原样回填给编辑器（innerHTML），历史数据可能带脚本/事件属性，先洗一遍
        content = htmlsan.clean(doc.DocContent or "")
        gjdata = doc.gjdata.strftime("%Y-%m-%d") if doc.gjdata else ""
        doc_type = _doc_type(doc.type)
        status = _status(doc.status)
        submit_time = _fmt_datetime(doc.DocData)
        modtime = doc.modtime.strftime("%Y-%m-%d") if doc.modtime else ""
        reporter_uid = doc.Reporter or 0
        base_ver = to_int(doc.ver, 0)
        row_ver = to_int(doc.row_ver, 0)
        main_uid = reporter_uid
        reporter_name = ""

        if doc.modder:
            modder_name = (
                OAUser.objects.filter(pk=doc.modder).values_list("username", flat=True).first()
                or ""
            )

        with connection.cursor() as cur:
            cur.execute(
                "SELECT dr.user_id, u.username, dr.score FROM doc_reporters dr "
                "INNER JOIN oauser u ON u.id = dr.user_id "
                "WHERE dr.doc_id=%s ORDER BY dr.user_id",
                [doc_id],
            )
            for uid, name, score in cur.fetchall():
                uid = int(uid)
                bound_ids.append(uid)
                scores[uid] = "" if score is None else str(score)
                if uid == main_uid:
                    reporter_name = name or reporter_name

    if not reporter_name:
        reporter_name = "未知记者"

    users = list(OAUser.objects.order_by("id"))
    from core import rbac as _rbac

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
    if doc_id and reporter_uid:
        resolved = next((u.username for u in users if u.id == reporter_uid), "")
        if resolved:
            reporter_name = resolved

    # 作者候选活跃度：结合全站冷备池（热区/冷备篇数）与最近投稿时间判断；
    # 当前主记者、已在稿件上的合作记者与当前登录账号始终保留。
    pool_stats = pool_stats_by_reporter()
    latest_main = {
        int(row["Reporter"]): row["last"]
        for row in Doc.objects.filter(deleted_at__isnull=True, Reporter__gt=0)
        .values("Reporter")
        .annotate(last=Max("DocData"))
    }
    link_stats = {
        int(row["user"]): row
        for row in (
            DocReporter.objects.filter(doc__deleted_at__isnull=True)
            .values("user")
            .annotate(
                last=Max("doc__DocData"),
                hot=Count("doc", filter=Q(doc__pool=0)),
                cold=Count("doc", filter=Q(doc__pool=1)),
            )
        )
    }
    bound_set = set(bound_ids)
    now = datetime.now()
    reporter_rows = []
    for u in users:
        stat = pool_stats.get(u.id, {})
        linked = link_stats.get(u.id, {})
        hot = int(stat.get("hot", 0)) + int(linked.get("hot", 0) or 0)
        cold = int(stat.get("cold", 0)) + int(linked.get("cold", 0) or 0)
        dates = [d for d in (latest_main.get(u.id), linked.get("last")) if d]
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
                    "kind": 2 if to_int(tag["kind"], 3) == 2 else 3,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )

    if doc_id:
        current_platform = platform_service.platform_for_doc(doc_type)
    else:
        current_platform = platform_service.default_platform()
    platform_options = platform_service.choices(current_code=current_platform["code"])
    rules = doc_classify.load_rules()
    classify_data = doc_classify.suggest_document(title, content, rules)
    revision_items = _revision_items(doc_id, users_by_id, users_by_name) if doc_id else []
    revision_total = DocRevision.objects.filter(doc_id=doc_id).count() if doc_id else 0
    lock_others = _active_locks(doc_id, user.id) if doc_id else []

    rep_data = {
        "users": {str(u.id): (u.username or "") for u in users},
        "init": bound_ids,
        "scores": {str(uid): score for uid, score in scores.items()},
        "main": main_uid,
        "mainName": reporter_name,
        "isEditor": is_editor,
    }

    return render(
        request,
        "docs/form.html",
        {
            "doc_id": doc_id,
            "is_new": doc_id == 0,
            "title": title,
            "content": content,
            "gjdata": gjdata,
            "doc_type": doc_type,
            "status": status,
            "status_text": {0: "未审", 1: "已通过", 2: "未通过"}[status],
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
            "revision_items": revision_items,
            "revision_total": revision_total,
            "lock_others": lock_others,
        },
    )

def _sanitize_rev_diff(raw: str | None) -> str:
    return _REVDIFF_CLEAN.sub("", raw or "")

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

def _sync_reporters(cur, doc_id: int, rep_list_raw: str, main_uid: int, *, create: bool = False) -> None:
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
    current_main = Doc.objects.filter(pk=doc_id).values_list("Reporter", flat=True).first()
    if not current_main:
        Doc.objects.filter(pk=doc_id).update(Reporter=min(keep))

def _posted_state(request) -> dict:
    tag_values = request.POST.getlist("tagid") or [request.POST.get("tagid", "")]
    return {
        "title": request.POST.get("DocTitle", ""),
        "content": request.POST.get("EditorContent", ""),
        "gjdata": request.POST.get("gjdata", ""),
        "doctype": request.POST.get("doctype", ""),
        "status": request.POST.get("status", ""),
        "rep_list_cur": request.POST.get("repListCur", ""),
        "main_reporter": request.POST.get("mainReporter", ""),
        "tag_csv": ",".join(tag_values),
    }

def _conflict_page(request, doc_id: int, current: dict, my_state: dict):
    return render(
        request,
        "docs/conflict.html",
        {
            "doc_id": doc_id,
            "current": current,
            "my": my_state,
        },
    )

def _message_page(request, message: str, doc_id: int = 0, danger: bool = True, status: int = 200):
    return render(
        request,
        "docs/message.html",
        {"message": message, "doc_id": doc_id, "danger": danger},
        status=status,
    )

@role_required()
def docs_classify_preview(request):
    """编辑页草稿归类预览：按当前标题/正文计算建议，不写库。"""
    if request.method != "POST":
        return JsonResponse({"ok": False, "msg": "仅支持 POST"}, status=405)
    title = (request.POST.get("title") or "").strip()
    content = htmlsan.clean(request.POST.get("content") or "")
    rules = doc_classify.load_rules()
    suggestions = doc_classify.suggest_document(title, content, rules)
    return JsonResponse(
        {"ok": True, "suggestions": suggestions},
        json_dumps_params={"ensure_ascii": False},
    )


@require_POST
@role_required()
def doc_save(request, doc_id: int = 0):
    if not doc_id:
        denied = require_perm(request, "docs.create")
        if denied:
            return denied
    user = request.user
    is_editor = common.is_editor(user)
    title = (request.POST.get("DocTitle") or "").strip()
    # 入库前统一清洗：正文来自富文本编辑器，但请求可被构造（存储型 XSS 防线）
    content = htmlsan.clean(request.POST.get("EditorContent") or "")
    gjdata = _norm_date(request.POST.get("gjdata"))
    doctype_raw = (request.POST.get("doctype") or "").strip()
    if doctype_raw == "":
        doc_type = None
    else:
        chosen_platform = platform_service.resolve_platform(doctype_raw)
        doc_type = int(chosen_platform["legacy_type"]) if chosen_platform else None
    status_raw = (request.POST.get("status") or "").strip()
    status = int(status_raw) if is_editor and status_raw in ("0", "1", "2") else None
    base_ver = to_int(request.POST.get("baseVer"), 0)
    row_ver = to_int(request.POST.get("rowVer"), 0)
    force_ver = to_int(request.POST.get("forceVer"), 0)
    rev_diff = _sanitize_rev_diff(request.POST.get("RevDiff"))
    rep_list_cur = request.POST.get("repListCur") or ""
    main_raw = to_int(request.POST.get("mainReporter"), 0)
    main_reporter = main_raw if is_editor and main_raw > 0 and user_exists(main_raw) else 0
    tag_values = request.POST.getlist("tagid") or [request.POST.get("tagid", "")]
    tag_ids = _filter_tag_ids(tag_values)
    existing_type = (
        Doc.objects.filter(pk=doc_id).values_list("type", flat=True).first()
        if doc_id else None
    )

    # 保存时按已启用的「自动补齐」规则补齐空缺分类；不覆盖编辑已选值。
    default_legacy = platform_service.default_legacy_type()
    auto_rules = [rule for rule in doc_classify.load_rules() if rule.auto_fill]
    auto_sug = doc_classify.suggest_document(title, content, auto_rules)
    doctype_touched = (request.POST.get("doctypeTouched") or "").strip() == "1"
    if doc_id == 0:
        if not doctype_touched and auto_sug["platform"]:
            doc_type = int(auto_sug["platform"]["value"])
        elif doc_type is None:
            doc_type = default_legacy
    elif (
        not doctype_touched
        and auto_sug["platform"]
        and int(existing_type or 0) == default_legacy
    ):
        # 仅在稿件仍为默认平台时由规则推导新平台
        doc_type = int(auto_sug["platform"]["value"])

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
        return redirect(f"/docs/{doc_id}/edit/" if doc_id else "/docs/new/")

    if doc_id:
        doc = Doc.objects.filter(pk=doc_id).first()
        if doc is None:
            raise Http404
        if not _own_ok(user, doc):
            return _message_page(
                request,
                "无权限修改该稿件：记者仅能编辑自己参与或上稿的稿件",
                doc_id,
                danger=False,
                status=403,
            )

    # —— 乐观锁冲突预检（正文版 + 行版本）——
    if doc_id:
        current_ver = to_int(doc.ver, 0)
        current_row_ver = to_int(doc.row_ver, 0)
        # 兼容尚未提交 rowVer 的旧页面：先用 baseVer 作为行版本；若行版本已因
        # 元数据变更而前进，会自然进入冲突页，不会静默覆盖。
        effective_row_ver = row_ver or base_ver
        current_state = {
            "title": doc.DocTitle or "",
            "content": htmlsan.clean(doc.DocContent or ""),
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
            with connection.cursor() as cur:
                if doc_id:
                    # 行锁内重新读取：预检与写入之间可能有其他保存，必须二次校验。
                    old_row = (
                        Doc.objects.select_for_update()
                        .filter(pk=doc_id)
                        .values("DocContent", "ver", "row_ver")
                        .first()
                        or {}
                    )
                    old_ver = to_int(old_row.get("ver"), 0)
                    old_row_ver = to_int(old_row.get("row_ver"), 0)
                    if row_ver <= 0 or old_row_ver != row_ver:
                        updated = False
                    else:
                        # 是否变化以纯文本为准：加粗/改色/换行等格式调整不算内容修改
                        content_changed = _plain_text(old_row.get("DocContent")) != _plain_text(content)
                        updates = {"DocTitle": title, "DocContent": content}
                        if main_reporter:
                            updates["Reporter"] = main_reporter
                        if gjdata:
                            updates["gjdata"] = datetime.strptime(gjdata, "%Y-%m-%d")
                        if doc_type is not None:
                            updates["type"] = doc_type
                        if status is not None:
                            updates["status"] = status
                            updates["modder"] = user.id
                            updates["modtime"] = datetime.combine(date.today(), time.min)
                        # 行版本随任何持久化变化前进；正文版号仍只随正文变化。
                        updates["row_ver"] = F("row_ver") + 1
                        if content_changed:
                            updates["ver"] = F("ver") + 1
                        queryset = Doc.objects.filter(pk=doc_id, row_ver=row_ver)
                        if content_changed and base_ver > 0:
                            queryset = queryset.filter(ver=base_ver)
                        updated = queryset.update(**updates) > 0
                        if updated and content_changed:
                            diff = rev_diff
                            if not _rev_diff_has_text_change(diff):
                                diff = _fallback_rev_diff(old_row.get("DocContent"), content)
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
                            main_uid = main_reporter or to_int(
                                Doc.objects.filter(pk=doc_id).values_list("Reporter", flat=True).first(),
                                0,
                            )
                            _sync_reporters(cur, doc_id, rep_list_cur, main_uid)
                else:
                    # 编号纯追加（MAX+1），不填补回收站留下的空洞：见 doclist.next_doc_id
                    write_doc_id = next_doc_id()

                    reporter_uid = main_reporter if main_reporter else user.id
                    create_kwargs = {
                        "id": write_doc_id,
                        "DocTitle": title,
                        "DocData": datetime.now(),
                        "Reporter": reporter_uid,
                        "gjdata": datetime.strptime(gjdata, "%Y-%m-%d") if gjdata else None,
                        "DocContent": content,
                        "status": status if status is not None else 0,
                        "type": doc_type if doc_type is not None else 0,
                    }
                    if status is not None:
                        create_kwargs["modder"] = user.id
                        create_kwargs["modtime"] = datetime.combine(date.today(), time.min)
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
                    _sync_reporters(cur, write_doc_id, rep_list_cur, reporter_uid, create=True)

                if updated:
                    DocTag.objects.filter(doc_id=write_doc_id).delete()
                    if tag_ids:
                        DocTag.objects.bulk_create(
                            [DocTag(doc_id=write_doc_id, tag_id=tag_id)
                             for tag_id in tag_ids],
                            ignore_conflicts=True,
                        )
    except Exception as exc:  # noqa: BLE001 —— 保存失败必须转成可返回的错误页
        # 用户看到的是友好提示，完整栈进 journal（journalctl -u oa）
        logger.exception("稿件保存失败 doc_id=%s user=%s", doc_id or write_doc_id,
                         getattr(user, "id", "?"))
        return _message_page(
            request,
            f"稿件写入数据库时发生错误，内容尚未保存：{exc}",
            doc_id,
            status=500,
        )

    if not updated:
        current = Doc.objects.filter(pk=doc_id).values(
            "DocTitle", "DocContent", "ver", "row_ver"
        ).first()
        return _conflict_page(
            request,
            doc_id,
            {
                "title": (current or {}).get("DocTitle") or "",
                "content": htmlsan.clean((current or {}).get("DocContent") or ""),
                "ver": to_int((current or {}).get("ver"), 0),
                "row_ver": to_int((current or {}).get("row_ver"), 0),
            },
            _posted_state(request),
        )

    return redirect("docs_list")
