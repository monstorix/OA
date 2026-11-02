"""稿件域：列表 / 编辑 / 保存（对应旧站 gjgl.asp + DocEdit.asp + savedoc.asp 的核心子集）。

旧库表结构不做任何改动：读走 ORM 只读模型，写走参数化 SQL（必要时事务），
角色与归属规则沿用旧站：
- 记者（jz）列表仅见本人主记者稿件；编辑/管理员见全部；
- 记者只能打开/保存本人上稿或已绑定合作的稿件；
- 记者不能改审稿状态、不能改主记者；编辑/管理员可以。
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date, datetime, time, timedelta
from urllib.parse import quote

from django.db import connection, transaction
from django.db.models import F, OuterRef, Q, Subquery
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.utils.html import escape
from django.views.decorators.http import require_POST

from core.decorators import role_required
from core.doclist import collaborator_map as _collaborator_map
from core.doclist import doc_type_of as _doc_type
from core.doclist import fmt_datetime as _fmt_datetime
from core.doclist import fmt_play_date as _fmt_play_date
from core.doclist import status_of as _status
from core.doclist import tag_map as _tag_map
from core.docx_export import html_to_docx
from core.models import Doc, DocEditLock, DocformTpl, DocReporter, DocRevision, DocTag, OAUser, Tag
from core.tagconfig import platform_cfg as _platform_cfg
from core.tagconfig import tag_color as _tag_color

ROWS_PER_PAGE = 30
EDITOR_ROLES = {"bj", "admin"}
SORT_KEYS = {"id", "play", "submit", "reporter"}
EDITOR_UROLES = {"编辑", "管理员", "总监", "副总", "制片人", "责任编辑"}
_REVDIFF_CLEAN = re.compile(r"[^\t\x1e\x1f\x20-\uffff]")
_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")


def _is_editor(user) -> bool:
    return getattr(user, "role", "") in EDITOR_ROLES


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


def _to_int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


@role_required()
def doc_list(request):
    user = request.user
    sort_key = (request.GET.get("sort") or "").strip()
    sort_dir = (request.GET.get("dir") or "").strip()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"
    if sort_key not in SORT_KEYS:
        sort_key = ""

    queryset = Doc.objects.all()
    if getattr(user, "role", "") == "jz":
        queryset = queryset.filter(Reporter=user.id)

    total = queryset.count()
    total_pages = max(1, (total + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE)
    page = _to_int(request.GET.get("iPageNum"), 1)
    page = min(max(page, 1), total_pages)

    reporter_name = Subquery(
        OAUser.objects.filter(pk=OuterRef("Reporter")).values("username")[:1]
    )
    queryset = queryset.annotate(reporter_name=reporter_name)
    if sort_key == "play":
        order = F("gjdata").asc(nulls_last=True) if sort_dir == "asc" else F("gjdata").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "submit":
        order = F("DocData").asc(nulls_last=True) if sort_dir == "asc" else F("DocData").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "reporter":
        order = F("reporter_name").asc(nulls_last=True) if sort_dir == "asc" else F("reporter_name").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "id":
        queryset = queryset.order_by("id" if sort_dir == "asc" else "-id")
    else:
        queryset = queryset.order_by("-id")

    offset = (page - 1) * ROWS_PER_PAGE
    docs = list(queryset[offset : offset + ROWS_PER_PAGE])
    doc_ids = [d.id for d in docs]
    tags = _tag_map(doc_ids)
    collaborators = _collaborator_map(doc_ids)
    platforms = _platform_cfg()

    rows = []
    for doc in docs:
        status = _status(doc.status)
        dtype = _doc_type(doc.type)
        platform_name, platform_color = platforms[dtype]
        rows.append(
            {
                "id": doc.id,
                "title": doc.DocTitle or "",
                "submit": _fmt_datetime(doc.DocData),
                "play": _fmt_play_date(doc.gjdata),
                "reporter": doc.reporter_name or "未知记者",
                "status": status,
                "type": dtype,
                "platform_name": platform_name,
                "platform_color": platform_color,
                "tags": tags.get(doc.id, []),
                "extra_count": collaborators.get(doc.id, {}).get("count", 0),
                "extra_names": "、".join(collaborators.get(doc.id, {}).get("names", [])),
            }
        )

    current_sort = sort_key or "id"
    next_dir = "asc" if sort_dir == "desc" else "desc"

    denied_messages = {
        "edit": "无权限编辑该稿件：记者仅能编辑本人上稿或参与合作的稿件",
        "review": "无权限执行审稿操作：仅编辑与管理员可审稿",
        "del": "无权限删除稿件：仅编辑与管理员可删除",
        "area": "无权限访问该管理区域，已返回稿件库",
    }
    denied_msg = denied_messages.get((request.GET.get("denied") or "").strip(), "")
    if _is_editor(user):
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
            "is_editor": _is_editor(user),
            "newdoc_alert": _is_editor(user),
            "newest_doc_id": newest_doc_id,
            "denied_msg": denied_msg,
            "sort_key": sort_key,
            "sort_dir": sort_dir,
            "current_sort": current_sort,
            "next_dir": next_dir,
            "page_base": f"?sort={sort_key}&dir={sort_dir}&iPageNum=" if sort_key else "?iPageNum=",
            "next_url": request.get_full_path(),
            "tag_options": list(Tag.objects.exclude(kind=1).order_by("kind", "id")),
            "docform_templates": list(DocformTpl.objects.order_by("id")),
            "batch_msg": (
                f"已为 {request.GET.get('tagged')} 篇稿件挂接标签。"
                if (request.GET.get("tagged") or "").isdigit()
                else ("标签无效，未执行挂接。" if request.GET.get("tagged") == "bad" else "")
            ),
        },
    )


def docs_new_check(request):
    """新稿件轻量轮询：返回 since 之后的新稿件数与当前最大 ID。"""
    user = request.user
    if not getattr(user, "is_authenticated", False):
        return JsonResponse({"ok": False}, status=401)
    since = max(0, _to_int(request.GET.get("since"), 0))
    if not _is_editor(user):
        return JsonResponse({"ok": True, "cnt": 0, "maxId": since})
    max_id = Doc.objects.order_by("-id").values_list("id", flat=True).first() or 0
    count = Doc.objects.filter(id__gt=since).count() if max_id > since else 0
    return JsonResponse({"ok": True, "cnt": count, "maxId": max_id})


def _active_locks(doc_id: int, user_id: int) -> list[dict]:
    now = datetime.now()
    rows = (
        DocEditLock.objects.filter(
            doc_id=doc_id, hb_time__gte=now - timedelta(seconds=90)
        )
        .exclude(user_id=user_id)
        .order_by("user_id")
    )
    return [
        {
            "name": row.user_name or "未知用户",
            "secs": max(0, int((now - row.hb_time).total_seconds())) if row.hb_time else 0,
        }
        for row in rows
    ]


def doc_edit_lock(request, doc_id: int):
    """编辑软锁心跳：登记/释放本人标记，返回其他活跃编辑者。"""
    user = request.user
    if not getattr(user, "is_authenticated", False):
        return JsonResponse({"ok": False}, status=401)
    act = (request.GET.get("act") or "").strip()
    if act not in ("hb", "release") or not Doc.objects.filter(pk=doc_id).exists():
        return JsonResponse({"ok": False}, status=400)

    now = datetime.now()
    stale_before = now - timedelta(minutes=10)
    with connection.cursor() as cur:
        cur.execute("DELETE FROM doc_edit_locks WHERE hb_time < %s", [stale_before])
        if act == "release":
            cur.execute(
                "DELETE FROM doc_edit_locks WHERE doc_id=%s AND user_id=%s",
                [doc_id, user.id],
            )
        else:
            cur.execute(
                "INSERT INTO doc_edit_locks (doc_id,user_id,user_name,hb_time) "
                "VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
                "user_name=VALUES(user_name), hb_time=VALUES(hb_time)",
                [doc_id, user.id, user.username or "", now],
            )

    others = [] if act == "release" else _active_locks(doc_id, user.id)
    return JsonResponse({"ok": True, "others": others}, json_dumps_params={"ensure_ascii": False})


def _own_ok(user, doc) -> bool:
    if _is_editor(user):
        return True
    if not doc:
        return True
    if doc.Reporter == user.id:
        return True
    return DocReporter.objects.filter(doc_id=doc.id, user_id=user.id).exists()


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
        else:
            parts.append(chunk)
    return "".join(parts)


def _revision_items(doc_id: int, users_by_id: dict[int, str], users_by_name: dict[str, str]):
    revisions = list(DocRevision.objects.filter(doc_id=doc_id).order_by("-id")[:8])
    items = []
    for rev in revisions:
        rendered = _render_rev_diff(rev.diff_html)
        if not rendered:
            continue
        urole = users_by_id.get(rev.editor_id or 0) or users_by_name.get(rev.editor_name or "") or "记者"
        is_editor_rev = urole in EDITOR_UROLES
        items.append(
            {
                "name": rev.editor_name or "",
                "editor": is_editor_rev,
                "time": _fmt_datetime(rev.edit_time),
                "diff_html": rendered,
            }
        )
    return items


@role_required()
def doc_edit(request, doc_id: int = 0):
    user = request.user
    is_editor = _is_editor(user)
    doc = None
    base_ver = 0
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
            return render(request, "docs/notfound.html", status=404)
        if not _own_ok(user, doc):
            return redirect(f"/docs/?denied=edit")

        title = doc.DocTitle or ""
        content = doc.DocContent or ""
        gjdata = doc.gjdata.strftime("%Y-%m-%d") if doc.gjdata else ""
        doc_type = _doc_type(doc.type)
        status = _status(doc.status)
        submit_time = _fmt_datetime(doc.DocData)
        modtime = doc.modtime.strftime("%Y-%m-%d") if doc.modtime else ""
        reporter_uid = doc.Reporter or 0
        base_ver = _to_int(doc.ver, 0)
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

    users = list(OAUser.objects.order_by("id").values("id", "username", "urole"))
    users_by_id = {u["id"]: (u["urole"] or "") for u in users}
    users_by_name = {}
    for u in users:
        users_by_name.setdefault(u["username"] or "", u["urole"] or "")
    if doc_id and reporter_uid:
        resolved = next((u["username"] for u in users if u["id"] == reporter_uid), "")
        if resolved:
            reporter_name = resolved

    selected_tag_ids = list(
        DocTag.objects.filter(doc_id=doc_id).values_list("tags_id", flat=True)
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
                    "kind": 2 if _to_int(tag["kind"], 3) == 2 else 3,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )

    platforms = _platform_cfg()
    revision_items = _revision_items(doc_id, users_by_id, users_by_name) if doc_id else []
    lock_others = _active_locks(doc_id, user.id) if doc_id else []

    rep_data = {
        "users": {str(u["id"]): (u["username"] or "") for u in users},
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
            "is_editor": is_editor,
            "rep_data": rep_data,
            "rep_init_csv": ",".join(str(x) for x in bound_ids),
            "bound_ids": bound_ids,
            "reporter_users": [u for u in users if u["id"] != main_uid],
            "tag_json": ",".join(tag_json_parts),
            "tag_sel_csv": ",".join(str(x) for x in selected_tag_ids),
            "platform0_name": platforms[0][0],
            "platform1_name": platforms[1][0],
            "revision_items": revision_items,
            "lock_others": lock_others,
        },
    )


def _sanitize_rev_diff(raw: str | None) -> str:
    return _REVDIFF_CLEAN.sub("", raw or "")


def _rev_diff_has_text_change(diff_text: str) -> bool:
    for segment in diff_text.split("\x1e"):
        if segment[:1] in ("D", "I"):
            return True
    return False


def _filter_tag_ids(raw_values: list[str]) -> list[int]:
    ids: list[int] = []
    for raw in raw_values:
        for chunk in (raw or "").split(","):
            number = _to_int(chunk, 0)
            if number > 0 and number not in ids:
                ids.append(number)
    if not ids:
        return []
    kind_map = dict(Tag.objects.filter(id__in=ids).values_list("id", "kind"))
    selected: list[int] = []
    type_done = False
    for tag_id in ids:
        kind = kind_map.get(tag_id)
        if kind is None or _to_int(kind, 3) == 1:
            continue
        if _to_int(kind, 3) == 2:
            if not type_done:
                selected.append(tag_id)
                type_done = True
        else:
            selected.append(tag_id)
    return selected


def _user_exists(uid: int) -> bool:
    return uid > 0 and OAUser.objects.filter(pk=uid).exists()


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
        uid = _to_int(chunk, 0)
        if uid > 0:
            keep.add(uid)
    if _user_exists(main_uid):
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
    for uid in sorted(keep):
        cur.execute(
            "INSERT INTO doc_reporters (doc_id, user_id, score) VALUES (%s, %s, NULL) "
            "ON DUPLICATE KEY UPDATE user_id = user_id",
            [doc_id, uid],
        )
    current_main = Doc.objects.filter(pk=doc_id).values_list("Reporter", flat=True).first()
    if not current_main:
        Doc.objects.filter(pk=doc_id).update(Reporter=min(keep))


def _next_free_id() -> int:
    sql = (
        "SELECT COALESCE("
        "(SELECT MIN(g.gap) FROM ("
        "SELECT a.id + 1 AS gap FROM doc a LEFT JOIN doc b ON b.id = a.id + 1 WHERE b.id IS NULL"
        " UNION ALL "
        "SELECT 1 AS gap FROM (SELECT 1 AS one) x WHERE NOT EXISTS (SELECT 1 FROM doc WHERE id = 1)"
        ") g), (SELECT COALESCE(MAX(id), 0) + 1 FROM doc)) AS freeId"
    )
    with connection.cursor() as cur:
        cur.execute(sql)
        row = cur.fetchone()
    return int(row[0]) if row else 0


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


@require_POST
@role_required()
def doc_save(request, doc_id: int = 0):
    user = request.user
    is_editor = _is_editor(user)
    title = (request.POST.get("DocTitle") or "").strip()
    content = request.POST.get("EditorContent") or ""
    gjdata = _norm_date(request.POST.get("gjdata"))
    doctype_raw = (request.POST.get("doctype") or "").strip()
    doc_type = None if doctype_raw == "" else (1 if doctype_raw == "1" else 0)
    status_raw = (request.POST.get("status") or "").strip()
    status = int(status_raw) if is_editor and status_raw in ("0", "1", "2") else None
    base_ver = _to_int(request.POST.get("baseVer"), 0)
    force_ver = _to_int(request.POST.get("forceVer"), 0)
    rev_diff = _sanitize_rev_diff(request.POST.get("RevDiff"))
    rep_list_cur = request.POST.get("repListCur") or ""
    main_raw = _to_int(request.POST.get("mainReporter"), 0)
    main_reporter = main_raw if is_editor and main_raw > 0 and _user_exists(main_raw) else 0
    tag_values = request.POST.getlist("tagid") or [request.POST.get("tagid", "")]
    tag_ids = _filter_tag_ids(tag_values)

    if not title:
        return redirect(f"/docs/{doc_id}/edit/" if doc_id else "/docs/new/")

    if doc_id:
        doc = Doc.objects.filter(pk=doc_id).first()
        if doc is None:
            return render(request, "docs/notfound.html", status=404)
        if not _own_ok(user, doc):
            return _message_page(
                request,
                "无权限修改该稿件：记者仅能编辑自己参与或上稿的稿件",
                doc_id,
                danger=False,
                status=403,
            )

    # —— 乐观锁冲突预检（与旧站同口径）——
    if doc_id:
        current_ver = _to_int(doc.ver, 0)
        if force_ver > 0 and current_ver != force_ver:
            return _conflict_page(
                request,
                doc_id,
                {"title": doc.DocTitle or "", "content": doc.DocContent or "", "ver": current_ver},
                _posted_state(request),
            )
        if force_ver <= 0 and base_ver > 0 and current_ver != base_ver:
            return _conflict_page(
                request,
                doc_id,
                {"title": doc.DocTitle or "", "content": doc.DocContent or "", "ver": current_ver},
                _posted_state(request),
            )
        if force_ver > 0:
            base_ver = current_ver

    updated = True
    write_doc_id = doc_id
    try:
        with transaction.atomic():
            with connection.cursor() as cur:
                if doc_id:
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
                    queryset = Doc.objects.filter(pk=doc_id)
                    if base_ver > 0:
                        queryset = queryset.filter(ver=base_ver)
                        updates["ver"] = F("ver") + 1
                    updated_count = queryset.update(**updates)
                    if base_ver > 0 and updated_count == 0:
                        updated = False
                    if updated and base_ver > 0:
                        if _rev_diff_has_text_change(rev_diff):
                            cur.execute(
                                "INSERT INTO doc_revisions "
                                "(doc_id, ver, editor_id, editor_name, edit_time, diff_html, content) "
                                "VALUES (%s, %s, %s, %s, NOW(), %s, %s)",
                                [doc_id, base_ver + 1, user.id, user.username or "", rev_diff, content],
                            )
                        cur.execute(
                            "DELETE FROM doc_edit_locks WHERE doc_id=%s AND user_id=%s",
                            [doc_id, user.id],
                        )

                    if updated:
                        main_uid = main_reporter or _to_int(
                            Doc.objects.filter(pk=doc_id).values_list("Reporter", flat=True).first(),
                            0,
                        )
                        _sync_reporters(cur, doc_id, rep_list_cur, main_uid)
                else:
                    write_doc_id = _next_free_id()
                    for child_table in ("doc_revisions", "doc_edit_locks", "doc_reporters"):
                        cur.execute(f"DELETE FROM {child_table} WHERE doc_id=%s", [write_doc_id])

                    reporter_uid = main_reporter if main_reporter else user.id
                    columns = ["id", "DocTitle", "Docdata", "Reporter", "gjdata", "DocContent"]
                    values: list = [write_doc_id, title, datetime.now(), reporter_uid]
                    values.append(gjdata if gjdata else None)
                    values.append(content)
                    if status is not None:
                        columns.extend(["status", "modder", "modtime"])
                        values.extend([status, user.id, _today()])
                    else:
                        columns.append("status")
                        values.append(0)
                    columns.append("type")
                    values.append(doc_type if doc_type is not None else 0)
                    placeholders = ",".join(["%s"] * len(columns))
                    cur.execute(
                        f"INSERT INTO doc ({','.join(columns)}) VALUES ({placeholders})",
                        values,
                    )
                    _sync_reporters(cur, write_doc_id, rep_list_cur, reporter_uid, create=True)

                if updated:
                    cur.execute("DELETE FROM doc_tags WHERE doc_id=%s", [write_doc_id])
                    for tag_id in tag_ids:
                        cur.execute(
                            "INSERT INTO doc_tags (doc_id, tags_id) VALUES (%s, %s)",
                            [write_doc_id, tag_id],
                        )
    except Exception as exc:  # noqa: BLE001 —— 保存失败必须转成可返回的错误页
        return _message_page(
            request,
            f"稿件写入数据库时发生错误，内容尚未保存：{exc}",
            doc_id,
            status=500,
        )

    if not updated:
        current = Doc.objects.filter(pk=doc_id).values("DocTitle", "DocContent", "ver").first()
        return _conflict_page(
            request,
            doc_id,
            {
                "title": (current or {}).get("DocTitle") or "",
                "content": (current or {}).get("DocContent") or "",
                "ver": _to_int((current or {}).get("ver"), 0),
            },
            _posted_state(request),
        )

    return redirect("/docs/")


def _batch_ids(source) -> list[int]:
    values: list[int] = []
    raw = source.getlist("ids") if hasattr(source, "getlist") else []
    if not raw:
        raw = [source.get("ids", "")]
    for chunk in raw:
        for piece in (chunk or "").split(","):
            piece = piece.strip()
            if piece.isdigit():
                value = int(piece)
                if value > 0 and value not in values:
                    values.append(value)
    return values


def _safe_doc_filename(doc_id: int, title: str, used: set[str]) -> str:
    base = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", title or "").strip()[:80] or "未命名稿件"
    name = f"{doc_id}_{base}.docx"
    counter = 2
    while name in used:
        name = f"{doc_id}_{base}_{counter}.docx"
        counter += 1
    used.add(name)
    return name


def _docx_filename(title: str) -> str:
    base = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", title or "").strip()[:80] or "未命名稿件"
    return f"{base}.docx"


@require_POST
@role_required()
def doc_export_docx(request):
    """单篇稿件导出为原生 .docx。

    以**提交的标题与正文**为准，因此未保存的草稿也能导出（与旧站行为一致）。
    """
    title = (request.POST.get("DocTitle") or "").strip() or "未命名稿件"
    content = request.POST.get("EditorContent") or ""
    response = HttpResponse(
        html_to_docx(title, content),
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = (
        f"attachment; filename=\"doc.docx\"; filename*=UTF-8''{quote(_docx_filename(title))}"
    )
    return response


@role_required()
def doc_batch_download(request):
    ids = _batch_ids(request.GET)
    if not ids:
        return HttpResponseBadRequest("未选择稿件")
    if len(ids) > 100:
        return HttpResponseBadRequest("一次最多打包 100 篇稿件")
    user = request.user
    queryset = Doc.objects.filter(id__in=ids)
    if not _is_editor(user):
        bound_ids = set(
            DocReporter.objects.filter(doc_id__in=ids, user_id=user.id)
            .values_list("doc_id", flat=True)
        )
        queryset = queryset.filter(Q(Reporter=user.id) | Q(id__in=bound_ids))
    found = {doc.id: doc for doc in queryset}
    docs = [found[doc_id] for doc_id in ids if doc_id in found]
    if not docs:
        return HttpResponseBadRequest("没有可下载的稿件")

    platforms = _platform_cfg()
    users = dict(
        OAUser.objects.filter(id__in=[d.Reporter for d in docs if d.Reporter]).values_list("id", "username")
    )
    buffer = io.BytesIO()
    used_names: set[str] = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for doc in docs:
            dtype = _doc_type(doc.type)
            header = [
                "类型：" + platforms[dtype][0] + "　　记者：" + users.get(doc.Reporter, "未知记者"),
                "播出日期：" + (_fmt_play_date(doc.gjdata) or "—")
                + "　　提交：" + (_fmt_datetime(doc.DocData) or "—")
                + "　　审核：" + {1: "已通过", 2: "未通过"}.get(_status(doc.status), "未审"),
            ]
            data = html_to_docx(doc.DocTitle or "未命名稿件", doc.DocContent or "", header_lines=header)
            bundle.writestr(_safe_doc_filename(doc.id, doc.DocTitle or "", used_names), data)

    filename = f"稿件打包_{datetime.now().strftime('%Y%m%d%H%M')}_{len(docs)}篇.zip"
    response = HttpResponse(buffer.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = (
        f"attachment; filename=\"docs.zip\"; filename*=UTF-8''{quote(filename)}"
    )
    return response


@require_POST
@role_required()
def doc_batch_tag(request):
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")
    ids = _batch_ids(request.POST)
    tag_id = _to_int(request.POST.get("tagid"), 0)
    next_url = request.POST.get("next") or "/docs/"
    if not (next_url.startswith("/docs/") or next_url.startswith("/search/")):
        next_url = "/docs/"
    tag = Tag.objects.filter(pk=tag_id).first()
    if not ids or tag is None or _to_int(tag.kind, 3) not in (2, 3):
        separator = "&" if "?" in next_url else "?"
        return redirect(f"{next_url}{separator}tagged=bad")
    kind = _to_int(tag.kind, 3)
    existing = set(Doc.objects.filter(id__in=ids).values_list("id", flat=True))
    with transaction.atomic():
        with connection.cursor() as cur:
            for doc_id in ids:
                if doc_id not in existing:
                    continue
                if kind == 2:
                    cur.execute(
                        "DELETE FROM doc_tags WHERE doc_id=%s AND tags_id IN "
                        "(SELECT id FROM tags WHERE kind=2)",
                        [doc_id],
                    )
                cur.execute(
                    "INSERT INTO doc_tags (doc_id,tags_id) VALUES (%s,%s) "
                    "ON DUPLICATE KEY UPDATE tags_id=tags_id",
                    [doc_id, tag_id],
                )
    separator = "&" if "?" in next_url else "?"
    return redirect(f"{next_url}{separator}tagged={len(existing)}")


@require_POST
@role_required()
def doc_review(request, doc_id: int, st: int):
    if not _is_editor(request.user):
        return redirect("/docs/?denied=review")
    if st not in (1, 2):
        return HttpResponseBadRequest("审稿状态不合法")
    doc = Doc.objects.filter(pk=doc_id).first()
    if doc is None:
        return render(request, "docs/notfound.html", status=404)
    Doc.objects.filter(pk=doc_id).update(
        status=st, modder=request.user.id, modtime=datetime.now()
    )
    return redirect("/docs/")


@require_POST
@role_required()
def doc_delete(request, doc_id: int):
    if not _is_editor(request.user):
        return redirect("/docs/?denied=del")
    if not Doc.objects.filter(pk=doc_id).exists():
        return render(request, "docs/notfound.html", status=404)
    with transaction.atomic():
        DocTag.objects.filter(doc_id=doc_id).delete()
        DocReporter.objects.filter(doc_id=doc_id).delete()
        DocRevision.objects.filter(doc_id=doc_id).delete()
        DocEditLock.objects.filter(doc_id=doc_id).delete()
        Doc.objects.filter(pk=doc_id).delete()
    return redirect("/docs/")
