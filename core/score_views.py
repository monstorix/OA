"""稿件计分：集中计分页、批量保存与月度报表（仅允许计分的平台）。"""

from __future__ import annotations

import io

import re
from collections import OrderedDict, defaultdict
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db import connection, transaction
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from core import rbac
from core.decorators import require_perm
from core.doclist import fmt_datetime, fmt_play_date, short_datetime, tag_map
from core.forms import ScoreSaveForm
from core.http_utils import xlsx_response
from core.models import Doc, DocReporter, DocTag, OAUser, Tag
from core.siteconfig import score_total, site_name
from core import platforms as platform_service
from core import scope as doc_scope
from core import doclist
from core import review as review_service

MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
# 得分允许一位小数（2.3）；DB 的 decimal(4,1) 也是这个精度
SCORE_RE = re.compile(r"^\d{1,3}(?:\.\d)?$")
# 2.30 / 2.00 这类尾零写法先归一，再按上面的口径校验
SCORE_TRAIL_RE = re.compile(r"^\d{1,3}\.\d{1,2}$")


def _fmt_score(value) -> str:
    """得分展示：去掉无意义的尾零（2.0→2，2.30→2.3）。"""
    if value is None:
        return ""
    text = format(Decimal(value).normalize(), "f")
    return text or "0"

def _month_norm(raw: str | None) -> str:
    value = (raw or "").strip()
    if MONTH_RE.match(value):
        return value
    today = date.today()
    return f"{today.year:04d}-{today.month:02d}"

def _month_bounds(value: str) -> tuple[date, date, str, str]:
    year, month = (int(part) for part in value.split("-"))
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1)
        prev_value = f"{year:04d}-11"
        next_value = f"{year + 1:04d}-01"
    elif month == 1:
        end = date(year, 2, 1)
        prev_value = f"{year - 1:04d}-12"
        next_value = f"{year:04d}-02"
    else:
        end = date(year, month + 1, 1)
        prev_value = f"{year:04d}-{month - 1:02d}"
        next_value = f"{year:04d}-{month + 1:02d}"
    return start, end, prev_value, next_value

def _bindings(ids: list[int]) -> dict[int, list[dict]]:
    result: dict[int, list[dict]] = {}
    if not ids:
        return result
    links = list(
        DocReporter.objects.filter(doc_id__in=ids)
        .order_by("doc_id", "user_id")
        .values_list("doc_id", "user_id", "score")
    )
    users = {
        user.id: user.username or ""
        for user in OAUser.objects.filter(
            id__in={int(uid) for _, uid, _ in links}
        )
    }
    for doc_id, user_id, score in links:
        result.setdefault(int(doc_id), []).append(
            {
                "uid": int(user_id),
                "name": users.get(int(user_id), "（已删除用户）"),
                # Decimal 原样保留一位小数，展示用 score_text（2.0→2）
                "score": score,
                "score_text": _fmt_score(score),
            }
        )
    return result

def _valid_doc_ids(ids: list[int], start: date, end: date, user=None) -> set[int]:
    if not ids:
        return set()
    queryset = (
        Doc.objects.filter(
            id__in=ids, submitted_at__gte=start, submitted_at__lt=end,
            deleted_at__isnull=True,
        )
        .filter(platform_service.scorable_q())
    )
    if user is not None:
        queryset = queryset.filter(doc_scope.filter_q(user))
    return set(queryset.values_list("id", flat=True))

def _int(raw) -> int:
    value = str(raw or "").strip()
    return int(value) if value.isdigit() else 0


def _score_group_valid(participant_count: int, filled: int,
                       summary: Decimal, total: int) -> bool:
    """计分保存口径。

    - 全部留空：视为清空该稿计分；
    - 单人稿件：0~满分皆可，**不要求打满**（短稿可能只记 6/8 分）；
    - 2~3 人合作稿件：各人 0~满分，**分配合计也不要求等于满分**，
      但不得超过满分（如 6 分稿件可拆成 3+3 或 4+2）。

    站点设置的 ``score_total`` 是每稿满分：单人与多人都只是上限，不是必须
    达到的分数。
    """
    if participant_count <= 0 or participant_count > 3:
        return False
    if filled == 0:
        return True
    return summary <= Decimal(total)


@login_required
def score_page(request):
    denied = require_perm(request, "scores.view", raise_exception=True)
    if denied:
        return denied
    month = _month_norm(request.GET.get("m"))
    start, end, prev_month, next_month = _month_bounds(month)
    is_editor = rbac.has_perm(request.user, "scores.edit")
    total = score_total()
    # 列表显示范围与稿件库一致：记者可阅读他稿，但计分默认只看本人参与，
    # 需要时通过范围筛选器切换到本组/全部（不得超过身份组的可阅读范围）。
    list_scope_choices = doc_scope.list_scope_choices(request.user)
    default_list_scope = doc_scope.default_list_scope(request.user)
    list_scope = doc_scope.resolve_list_scope(request.user, request.GET.get("scope"))
    # 记者/标签筛选对所有角色开放；列表范围之外的稿件不会出现，
    # 因此选他人时会得到空结果，用 filter_hint 说明原因。
    reporter_filter = _int(request.GET.get("jf"))
    tag_filter = _int(request.GET.get("tg"))

    month_docs = (Doc.objects
                  .select_related("platform")
                  .filter(submitted_at__gte=start, submitted_at__lt=end)
                  .filter(platform_service.scorable_q())
                  .filter(doclist.pool_q(doclist.archive_include_enabled())))
    filtered = month_docs.filter(doc_scope.list_filter_q(request.user, list_scope))
    if reporter_filter:
        filtered = filtered.filter(
            id__in=DocReporter.objects.filter(user_id=reporter_filter).values("doc_id")
        )
    if tag_filter:
        filtered = filtered.filter(
            id__in=DocTag.objects.filter(tag_id=tag_filter).values("doc_id")
        )

    count_docs = filtered.count()
    docs = list(filtered.order_by("-id")[:500])
    doc_ids = [doc.id for doc in docs]
    bind = _bindings(doc_ids)
    tags = tag_map(doc_ids)

    if is_editor:
        mine_score = None
    else:
        mine_total = DocReporter.objects.filter(
            doc_id__in=filtered.values("id"), user_id=request.user.id
        ).aggregate(total=Sum("score"))["total"]
        mine_score = _fmt_score(mine_total or 0)

    reporter_options = list(
        OAUser.objects.filter(
            id__in=DocReporter.objects.filter(doc_id__in=month_docs.values("id")).values("user_id")
        ).order_by("username")
    )
    tag_options = list(Tag.objects.order_by("kind", "id"))

    rows = []
    pairs: list[str] = []
    review_snapshot = review_service.load_snapshot()
    for doc in docs:
        participants = bind.get(doc.id, [])
        platform = platform_service.platform_for_doc(doc.platform)
        state = review_service.basic_state(doc, review_snapshot)
        status_code = state["status"]
        row = {
            "doc": doc,
            "title": doc.title or "",
            "status_code": status_code,
            "status_text": state["status_text"],
            "status_tip": state["status_tip"],
            "review_stale": state["stale"],
            "review_approved_ver": state["approved_ver"],
            "review_ver": state["ver"],
            "play_date": fmt_play_date(doc.play_at),
            "submit_date": fmt_datetime(doc.submitted_at),
            "play_short": short_datetime(fmt_play_date(doc.play_at)),
            "submit_short": short_datetime(fmt_datetime(doc.submitted_at)),
            "platform_code": platform["code"],
            "platform_name": platform["name"],
            "platform_color": platform["color"],
            "platform_icon": platform["icon"],
            "tags": tags.get(doc.id, []),
            "participants": participants,
            "p_count": len(participants),
            "names": "、".join(p["name"] for p in participants),
            "can_score": is_editor and 0 < len(participants) <= 3,
        }
        if row["can_score"]:
            for participant in participants:
                pairs.append(f"{doc.id}_{participant['uid']}")
        rows.append(row)

    scope_q = f"&scope={list_scope}" if list_scope != default_list_scope else ""
    filter_q = scope_q
    if reporter_filter:
        filter_q += f"&jf={reporter_filter}"
    if tag_filter:
        filter_q += f"&tg={tag_filter}"

    saved_raw = request.GET.get("saved")
    skipped_raw = request.GET.get("skipped")
    saved_count = int(saved_raw) if (saved_raw or "").isdigit() else None
    skipped_count = int(skipped_raw) if (skipped_raw or "").isdigit() else 0
    notice = ""
    warning = ""
    if saved_count is not None:
        if saved_count == 0 and skipped_count == 0:
            notice = "没有可保存的计分。"
        else:
            notice = f"已保存 {saved_count} 篇稿件的计分。"
        if skipped_count:
            warning = (
                f"{skipped_count} 篇因无绑定记者、综合报道、分数超出满分"
                "或分配合计超过满分而被跳过。"
            )

    active_filters = []
    if reporter_filter:
        name = next((u.username for u in reporter_options if u.id == reporter_filter), str(reporter_filter))
        active_filters.append("记者：%s" % name)
    if tag_filter:
        name = next((t.name for t in tag_options if t.id == tag_filter), str(tag_filter))
        active_filters.append("标签：%s" % name)
    adv_count = sum(1 for value in (reporter_filter, tag_filter) if value)
    filter_hint = ""
    if (
        list_scope == doc_scope.SCOPE_OWN
        and reporter_filter
        and reporter_filter != request.user.id
    ):
        filter_hint = "当前范围仅显示本人参与的稿件，选择其他记者时结果为空；可在工具栏切换范围。"
    scorable_names = "、".join(
        item["name"] for item in platform_service.scorable_platforms()
    )

    return render(
        request,
        "scores/index.html",
        {
            "month": month,
            "prev_month": prev_month,
            "next_month": next_month,
            "filter_q": filter_q,
            "scope_q": scope_q,
            "list_scope": list_scope,
            "list_scope_choices": list_scope_choices,
            "default_list_scope": default_list_scope,
            "month_start": start,
            "month_end": end,
            "total": total,
            "scorable_names": scorable_names,
            "is_editor": is_editor,
            "count_docs": count_docs,
            "mine_score": mine_score,
            "rows": rows,
            "pairs": ",".join(pairs),
            "reporter_options": reporter_options,
            "tag_options": tag_options,
            "jf": reporter_filter,
            "tg": tag_filter,
            "active_filters": active_filters,
            "adv_active": bool(adv_count),
            "adv_count": adv_count,
            "filter_hint": filter_hint,
            "notice": notice,
            "warning": warning,
        },
    )

@login_required
def score_save(request):
    if request.method != "POST":
        return redirect("scores")
    denied = require_perm(request, "scores.edit", raise_exception=True)
    if denied:
        return denied
    score_form = ScoreSaveForm(request.POST)
    score_form.is_valid()
    month = score_form.cleaned_data["m"]
    posted = score_form.cleaned_data["pairs"]
    start, end, _, _ = _month_bounds(month)
    total = score_total()

    if not posted:
        return redirect(f"{reverse('scores')}?m={month}&saved=0&skipped=0")

    doc_ids = list(posted.keys())[:500]
    valid = _valid_doc_ids(doc_ids, start, end, request.user)
    bind = _bindings(doc_ids)
    saved = 0
    skipped = 0
    for doc_id, posted_uids in posted.items():
        participants = bind.get(doc_id, [])
        if doc_id not in valid or not participants or len(participants) > 3:
            skipped += 1
            continue
        bound_uids = {p["uid"] for p in participants}
        if posted_uids != bound_uids:
            skipped += 1
            continue
        values: dict[int, Decimal | None] = {}
        filled = 0
        summary = Decimal("0")
        ok = True
        for uid in posted_uids:
            if uid not in bound_uids:
                continue
            raw = score_form.score_value(doc_id, uid)
            if raw == "":
                values[uid] = None
                continue
            # 允许 2.30 这类尾零写法，归一后再校验（只接受一位有效小数）
            if SCORE_TRAIL_RE.match(raw):
                raw = raw.rstrip("0").rstrip(".")
            if not SCORE_RE.match(raw):
                ok = False
                break
            # 一位小数（2.3）；用 Decimal 求和，避免 0.1+0.2 的浮点误差
            score = Decimal(raw)
            if score > total:
                ok = False
                break
            values[uid] = score
            filled += 1
            summary += score
        if not ok or not _score_group_valid(len(participants), filled, summary, total):
            skipped += 1
            continue
        with transaction.atomic():
            # 复合键表用 ORM upsert：MariaDB/PostgreSQL 都走同一语义，且保留 score
            for uid, score in values.items():
                DocReporter.objects.update_or_create(
                    doc_id=doc_id, user_id=uid,
                    defaults={"score": score},
                )
        saved += 1

    query = urlencode({"m": month, "saved": saved, "skipped": skipped})
    return redirect(f"{reverse('scores')}?{query}")

def _report_groups(start: date, end: date, user=None, list_scope=None):
    queryset = (
        Doc.objects.filter(
            submitted_at__gte=start, submitted_at__lt=end, deleted_at__isnull=True,
        )
        .filter(platform_service.scorable_q())
    )
    if user is not None:
        if list_scope:
            queryset = queryset.filter(doc_scope.list_filter_q(user, list_scope))
        else:
            queryset = queryset.filter(doc_scope.filter_q(user))
    docs = {
        doc.id: doc.title or ""
        for doc in queryset
    }
    links = list(
        DocReporter.objects.filter(doc_id__in=docs)
        .values_list("doc_id", "user_id", "score")
    )
    users = {
        user.id: user.username or ""
        for user in OAUser.objects.filter(
            id__in={int(uid) for _, uid, _ in links}
        )
    }
    grouped: dict[str, list] = defaultdict(list)
    for doc_id, user_id, score in links:
        name = users.get(int(user_id), "（已删除用户）")
        grouped[name].append(
            {"id": int(doc_id), "title": docs.get(int(doc_id), ""), "score": score}
        )
    result: "OrderedDict[str, list]" = OrderedDict()
    for name in sorted(grouped.keys()):
        result[name] = sorted(grouped[name], key=lambda item: item["id"], reverse=True)
    return result

@login_required
def score_report(request):
    if not rbac.has_perm(request.user, "scores.edit"):
        return HttpResponse("无月报导出权限", status=403)
    month = _month_norm(request.GET.get("m"))
    start, end, _, _ = _month_bounds(month)
    list_scope = doc_scope.resolve_list_scope(request.user, request.GET.get("scope"))
    groups = _report_groups(start, end, request.user, list_scope)

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "稿件计分"
    ws.sheet_view.showGridLines = False
    thin = Side(style="thin", color="8EA9CF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="DCE6F1")
    group_fill = PatternFill("solid", fgColor="EAEFF7")
    sub_fill = PatternFill("solid", fgColor="F5F5F5")

    ws.merge_cells("A1:C1")
    ws["A1"] = f"{site_name()} 稿件计分月报"
    ws["A1"].font = Font(size=16, bold=True)
    ws["A1"].alignment = Alignment(horizontal="center")
    ws.merge_cells("A2:C2")
    scorable_names = "、".join(
        item["name"] for item in platform_service.scorable_platforms()
    )
    ws["A2"] = f"统计月份：{month}（计分平台：{scorable_names or '无'}，一稿多记分别计入）"
    ws["A2"].font = Font(size=10, color="555555")
    ws["A2"].alignment = Alignment(horizontal="left")

    header_row = 4
    for col, text in enumerate(["序号", "稿件标题", "得分"], start=1):
        cell = ws.cell(row=header_row, column=col, value=text)
        cell.font = Font(bold=True)
        cell.fill = head_fill
        cell.border = border
        cell.alignment = Alignment(horizontal="center", vertical="center")

    row_index = header_row + 1
    grand_docs = 0
    grand_score = Decimal("0")
    for rname, items in groups.items():
        ws.merge_cells(start_row=row_index, start_column=1, end_row=row_index, end_column=3)
        cell = ws.cell(row=row_index, column=1, value=f"记者：{rname}（{len(items)} 篇）")
        cell.font = Font(bold=True)
        cell.fill = group_fill
        cell.border = border
        row_index += 1
        subtotal = Decimal("0")
        for index, item in enumerate(items, start=1):
            ws.cell(row=row_index, column=1, value=index).border = border
            title_cell = ws.cell(row=row_index, column=2, value=item["title"])
            title_cell.border = border
            title_cell.alignment = Alignment(wrap_text=True, vertical="center")
            score_cell = ws.cell(
                row=row_index,
                column=3,
                # 保留一位小数；openpyxl 用 float 写出，避免 Decimal 被当文本
                value="" if item["score"] is None else float(item["score"]),
            )
            score_cell.border = border
            score_cell.alignment = Alignment(horizontal="center", vertical="center")
            subtotal += item["score"] or Decimal("0")
            row_index += 1
        ws.merge_cells(start_row=row_index, start_column=1, end_row=row_index, end_column=2)
        cell = ws.cell(row=row_index, column=1, value=f"小计：{len(items)} 篇")
        cell.font = Font(bold=True)
        cell.fill = sub_fill
        cell.border = border
        total_cell = ws.cell(row=row_index, column=3, value=float(subtotal))
        total_cell.font = Font(bold=True)
        total_cell.fill = sub_fill
        total_cell.border = border
        total_cell.alignment = Alignment(horizontal="center")
        row_index += 1
        grand_docs += len(items)
        grand_score += subtotal

    ws.merge_cells(start_row=row_index, start_column=1, end_row=row_index, end_column=2)
    cell = ws.cell(row=row_index, column=1, value=f"总计：{grand_docs} 篇")
    cell.font = Font(bold=True)
    cell.fill = head_fill
    cell.border = border
    total_cell = ws.cell(row=row_index, column=3, value=float(grand_score))
    total_cell.font = Font(bold=True)
    total_cell.fill = head_fill
    total_cell.border = border
    total_cell.alignment = Alignment(horizontal="center")

    ws.column_dimensions[get_column_letter(1)].width = 10
    ws.column_dimensions[get_column_letter(2)].width = 58
    ws.column_dimensions[get_column_letter(3)].width = 12
    ws.freeze_panes = f"A{header_row + 1}"

    output = f"score_{month}.xlsx"
    buffer = io.BytesIO()
    wb.save(buffer)
    return xlsx_response(buffer.getvalue(), output)
