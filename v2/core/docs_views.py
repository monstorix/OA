"""稿件域：列表 / 编辑 / 保存（对应旧站 gjgl.asp + DocEdit.asp + savedoc.asp 的核心子集）。

旧库表结构不做任何改动：读走 ORM 只读模型，写走参数化 SQL（必要时事务），
角色与归属规则沿用旧站：
- 记者（jz）列表仅见本人主记者稿件；编辑/管理员见全部；
- 记者只能打开/保存本人上稿或已绑定合作的稿件；
- 记者不能改审稿状态、不能改主记者；编辑/管理员可以。
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime

from django.db import connection, transaction
from django.db.models import F, OuterRef, Subquery
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.utils.html import escape
from django.views.decorators.http import require_POST

from core.decorators import role_required
from core.models import Doc, DocRevision, OAUser, SiteSetting, Tag

ROWS_PER_PAGE = 30
EDITOR_ROLES = {"bj", "admin"}
SORT_KEYS = {"id", "play", "submit", "reporter"}
EDITOR_UROLES = {"编辑", "管理员", "总监", "副总", "制片人", "责任编辑"}
DEFAULT_PLATFORM = {
    0: ("标准", "#D6EAF8"),
    1: ("新媒", "#FCF3CF"),
}
_REVDIFF_CLEAN = re.compile(r"[^\t\x1e\x1f\x20-\uffff]")
_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_SAFE_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{1,6}$")


def _is_editor(user) -> bool:
    return getattr(user, "role", "") in EDITOR_ROLES


def _fmt_datetime(value: datetime | None) -> str:
    return value.strftime("%Y/%m/%d %H:%M") if value else ""


def _fmt_play_date(value: datetime | None) -> str:
    if not value:
        return ""
    if value.hour == 0 and value.minute == 0 and value.second == 0:
        return value.strftime("%Y-%m-%d")
    return value.strftime("%Y-%m-%d %H:%M:%S")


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


def _tag_color(raw: str | None) -> str:
    value = (raw or "").strip()
    return value if _SAFE_COLOR_RE.match(value) else "#E5ECF9"


def _platform_cfg() -> dict[int, tuple[str, str]]:
    names = dict(DEFAULT_PLATFORM)
    rows = SiteSetting.objects.filter(
        setting_key__in=[
            "tag_platform_0_name",
            "tag_platform_0_color",
            "tag_platform_1_name",
            "tag_platform_1_color",
        ]
    ).values_list("setting_key", "setting_value")
    for key, value in rows:
        text = (value or "").strip()
        if not text:
            continue
        if key == "tag_platform_0_name":
            names[0] = (text[:20], names[0][1])
        elif key == "tag_platform_0_color":
            names[0] = (names[0][0], _tag_color(text))
        elif key == "tag_platform_1_name":
            names[1] = (text[:20], names[1][1])
        elif key == "tag_platform_1_color":
            names[1] = (names[1][0], _tag_color(text))
    return names


def _status(value) -> int:
    """审稿状态：0=未审 1=通过 2=不通过（历史 NULL 视为未审）。"""
    number = _to_int(value, 0)
    return number if number in (0, 1, 2) else 0


def _doc_type(value) -> int:
    """稿件类型：0=标准 1=新媒（其余归标准）。"""
    return 1 if _to_int(value, 0) == 1 else 0


def _in_clause(ids: list[int]) -> tuple[str, list[int]]:
    return ",".join(["%s"] * len(ids)), list(ids)


def _tag_map(doc_ids: list[int]) -> dict[int, list[dict]]:
    if not doc_ids:
        return {}
    placeholder, params = _in_clause(doc_ids)
    with connection.cursor() as cur:
        cur.execute(
            "SELECT dt.doc_id, t.id, t.name, t.color, t.kind "
            "FROM doc_tags dt INNER JOIN tags t ON dt.tags_id = t.id "
            f"WHERE dt.doc_id IN ({placeholder}) ORDER BY dt.doc_id, t.id",
            params,
        )
        rows = cur.fetchall()
    result: dict[int, list[dict]] = {}
    for doc_id, tag_id, name, color, kind in rows:
        kind = _to_int(kind, 3)
        result.setdefault(int(doc_id), []).append(
            {
                "id": int(tag_id),
                "name": name or "",
                "color": _tag_color(color),
                "kind": 2 if kind == 2 else 3,
            }
        )
    return result


def _collaborator_map(doc_ids: list[int]) -> dict[int, dict]:
    """合作记者（绑定表中主记者以外的记者），一次 IN 查询取回。"""
    if not doc_ids:
        return {}
    placeholder, params = _in_clause(doc_ids)
    with connection.cursor() as cur:
        cur.execute(
            "SELECT dr.doc_id, u.username FROM doc_reporters dr "
            "INNER JOIN oauser u ON u.id = dr.user_id "
            "INNER JOIN doc d ON d.id = dr.doc_id "
            f"WHERE dr.doc_id IN ({placeholder}) AND dr.user_id <> d.Reporter "
            "ORDER BY dr.doc_id, dr.user_id",
            params,
        )
        rows = cur.fetchall()
    result: dict[int, dict] = {}
    for doc_id, name in rows:
        item = result.setdefault(int(doc_id), {"count": 0, "names": []})
        item["count"] += 1
        item["names"].append(name or "")
    return result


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

    return render(
        request,
        "docs/list.html",
        {
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "is_editor": _is_editor(user),
            "denied_msg": denied_msg,
            "sort_key": sort_key,
            "sort_dir": sort_dir,
            "current_sort": current_sort,
            "next_dir": next_dir,
            "page_base": f"?sort={sort_key}&dir={sort_dir}&iPageNum=" if sort_key else "?iPageNum=",
        },
    )


def _own_ok(user, doc) -> bool:
    if _is_editor(user):
        return True
    if not doc:
        return True
    if doc.Reporter == user.id:
        return True
    with connection.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM doc_reporters WHERE doc_id=%s AND user_id=%s LIMIT 1",
            [doc.id, user.id],
        )
        return cur.fetchone() is not None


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

        if modtime:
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

    with connection.cursor() as cur:
        cur.execute("SELECT tags_id FROM doc_tags WHERE doc_id=%s", [doc_id])
        selected_tag_ids = [int(row[0]) for row in cur.fetchall()]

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


def _message_page(request, message: str, doc_id: int = 0, danger: bool = True):
    return render(
        request,
        "docs/message.html",
        {"message": message, "doc_id": doc_id, "danger": danger},
        status=403 if danger and "权限" in message else 200,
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
            return _message_page(request, "无权限修改该稿件：记者仅能编辑自己参与或上稿的稿件", doc_id, danger=False)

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
    try:
        with transaction.atomic():
            with connection.cursor() as cur:
                if doc_id:
                    sets = ["DocTitle=%s"]
                    params: list = [title]
                    if main_reporter:
                        sets.append("Reporter=%s")
                        params.append(main_reporter)
                    if gjdata:
                        sets.append("gjdata=%s")
                        params.append(gjdata)
                    sets.append("DocContent=%s")
                    params.append(content)
                    if doc_type is not None:
                        sets.append("type=%s")
                        params.append(doc_type)
                    if status is not None:
                        sets.append("status=%s")
                        sets.append("modder=%s")
                        sets.append("modtime=%s")
                        params.extend([status, user.id, _today()])
                    where = "id=%s"
                    where_params: list = [doc_id]
                    if base_ver > 0:
                        sets.append("ver = ver + 1")
                        where += " AND ver=%s"
                        where_params.append(base_ver)
                    cur.execute(
                        "UPDATE doc SET " + ", ".join(sets) + " WHERE " + where,
                        params + where_params,
                    )
                    if base_ver > 0 and cur.rowcount == 0:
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
                        keep: set[int] = set()
                        if rep_list_cur.strip():
                            for chunk in rep_list_cur.split(","):
                                uid = _to_int(chunk, 0)
                                if uid > 0:
                                    keep.add(uid)
                        main_uid = _to_int(
                            Doc.objects.filter(pk=doc_id).values_list("Reporter", flat=True).first(),
                            0,
                        )
                        if _user_exists(main_uid):
                            keep.add(main_uid)
                        if keep:
                            cur.execute(
                                "SELECT user_id FROM doc_reporters WHERE doc_id=%s", [doc_id]
                            )
                            existing = {int(row[0]) for row in cur.fetchall()}
                            stale = existing - keep
                            if stale:
                                cur.execute(
                                    "DELETE FROM doc_reporters WHERE doc_id=%s AND user_id IN ("
                                    + ",".join(["%s"] * len(stale))
                                    + ")",
                                    [doc_id, *sorted(stale)],
                                )
                            for uid in sorted(keep):
                                cur.execute(
                                    "INSERT INTO doc_reporters (doc_id, user_id, score) "
                                    "VALUES (%s, %s, NULL) "
                                    "ON DUPLICATE KEY UPDATE user_id = user_id",
                                    [doc_id, uid],
                                )
                            cur.execute(
                                "UPDATE doc SET Reporter = "
                                "(SELECT MIN(user_id) FROM doc_reporters WHERE doc_id=%s) "
                                "WHERE id=%s AND (Reporter IS NULL OR Reporter = 0) "
                                "AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id=%s)",
                                [doc_id, doc_id, doc_id],
                            )
                else:
                    next_id = _next_free_id()
                    for child_table in ("doc_revisions", "doc_edit_locks", "doc_reporters"):
                        cur.execute(f"DELETE FROM {child_table} WHERE doc_id=%s", [next_id])

                    reporter_uid = main_reporter if main_reporter else user.id
                    columns = ["id", "DocTitle", "Docdata", "Reporter", "gjdata", "DocContent"]
                    values: list = [next_id, title, datetime.now(), reporter_uid]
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
                    if reporter_uid > 0:
                        cur.execute(
                            "INSERT INTO doc_reporters (doc_id, user_id) VALUES (%s, %s) "
                            "ON DUPLICATE KEY UPDATE user_id = user_id",
                            [next_id, reporter_uid],
                        )
                    doc_id = next_id

                if updated:
                    cur.execute("DELETE FROM doc_tags WHERE doc_id=%s", [doc_id])
                    for tag_id in tag_ids:
                        cur.execute(
                            "INSERT INTO doc_tags (doc_id, tags_id) VALUES (%s, %s)",
                            [doc_id, tag_id],
                        )
    except Exception as exc:  # noqa: BLE001 —— 保存失败必须转成可返回的错误页
        return _message_page(request, f"稿件写入数据库时发生错误，内容尚未保存：{exc}", doc_id)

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


@require_POST
@role_required()
def doc_review(request, doc_id: int, st: int):
    if not _is_editor(request.user):
        return redirect("/docs/?denied=review")
    if st not in (1, 2):
        return HttpResponseBadRequest("审稿状态不合法")
    with connection.cursor() as cur:
        cur.execute(
            "UPDATE doc SET status=%s, modder=%s, modtime=%s WHERE id=%s",
            [st, request.user.id, _today(), doc_id],
        )
    return redirect("/docs/")


@require_POST
@role_required()
def doc_delete(request, doc_id: int):
    if not _is_editor(request.user):
        return redirect("/docs/?denied=del")
    with transaction.atomic():
        with connection.cursor() as cur:
            for table in ("doc", "doc_tags", "doc_reporters", "doc_revisions", "doc_edit_locks"):
                cur.execute(f"DELETE FROM {table} WHERE " + ("id=%s" if table == "doc" else "doc_id=%s"), [doc_id])
    return redirect("/docs/")
