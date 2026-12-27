"""串联单列表：列表筛选、新建、挑稿件、选项、删除、追加稿件。

由原 rundown_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations





from datetime import date, datetime, time, timedelta
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, F, IntegerField, Max, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from django.views.decorators.http import require_POST

from core import columns as column_service
from core import office_pdf, rbac, rundown_rules, syslog
from core.doclist import collaborator_map, tag_map


from core import rd_templates
from core.formtypes import source_kinds, type_name_map
from core.models import Doc, DocReporter, DocTag, OAUser, Rundown, RundownItem, Tag
from core.output.templates import output_templates_for


from core.common import PAGE_SIZE, paginate, parse_date, to_int
from core.rd_common import (
    RUNDOWN_STATUS_OPTIONS,
    _col_suggestions,
    _doc_snapshots,
    _editor_area_guard,
    _item_counts,
    _parse_export_ids,
    _view_guard,
)

SORT_KEYS = ("date", "id", "title", "colname", "items")


@login_required
def rd_list(request):
    denied = _view_guard(request)
    if denied:
        return denied

    today = date.today()
    kw = (request.GET.get("kw") or "").strip()[:100]
    raw_from = (request.GET.get("from") or "").strip()
    raw_to = (request.GET.get("to") or "").strip()
    date_from = parse_date(raw_from)
    date_to = parse_date(raw_to)
    col_filter = (request.GET.get("col") or "").strip()[:50]
    status_raw = (request.GET.get("status") or "").strip()
    status_filter = status_raw if status_raw in ("0", "1", "2", "3", "4") else ""

    sort_key = (request.GET.get("sort") or "").strip()
    sort_key = sort_key if sort_key in SORT_KEYS else "date"
    sort_dir = (request.GET.get("dir") or "").strip()
    sort_dir = sort_dir if sort_dir in ("asc", "desc") else "desc"
    desc = sort_dir == "desc"

    queryset = Rundown.objects.all()
    if kw:
        queryset = queryset.filter(
            Q(title__icontains=kw)
            | Q(colname__icontains=kw)
            | Q(column__name__icontains=kw)
            | Q(creator_name__icontains=kw)
        )
    if date_from is not None:
        queryset = queryset.filter(rdate__gte=date_from)
    if date_to is not None:
        queryset = queryset.filter(rdate__lte=date_to)
    if col_filter:
        queryset = queryset.filter(column_service.rundown_column_q(col_filter))
    if status_filter:
        queryset = queryset.filter(status=int(status_filter))

    item_count_sq = (
        RundownItem.objects.filter(rundown_id=OuterRef("pk"))
        .values("rundown_id")
        .annotate(c=Count("id"))
        .values("c")
    )
    queryset = queryset.annotate(
        item_count=Coalesce(
            Subquery(item_count_sq, output_field=IntegerField()), Value(0)
        )
    )
    if sort_key == "items":
        order = ("-item_count", "-id") if desc else ("item_count", "id")
    else:
        order = {
            "date": ("-rdate", "-id") if desc else ("rdate", "id"),
            "id": ("-id",) if desc else ("id",),
            "title": ("-title", "-id") if desc else ("title", "id"),
            "colname": ("-colname", "-id") if desc else ("colname", "id"),
        }[sort_key]
    page_rows, page, total_pages, total = paginate(
        queryset.select_related("column").order_by(*order),
        request.GET.get("page"), PAGE_SIZE)
    counts = {row.id: row.item_count for row in page_rows}
    status_map = {
        value: {"label": label, "tone": tone, "icon": icon}
        for value, label, tone, icon in RUNDOWN_STATUS_OPTIONS
    }

    rows = []
    for row in page_rows:
        rows.append({
            "id": row.id,
            "date": row.rdate.strftime("%Y-%m-%d") if row.rdate else "",
            "title": row.title or "",
            "colname": column_service.rundown_column_name(row),
            "status": int(row.status or 0),
            "status_label": status_map.get(int(row.status or 0), status_map[0])["label"],
            "status_tone": status_map.get(int(row.status or 0), status_map[0])["tone"],
            "status_icon": status_map.get(int(row.status or 0), status_map[0])["icon"],
            "locked": bool(row.locked),
            "items": counts.get(row.id, 0),
            "creator": row.creator_name or "",
            "owner": row.owner_name or row.creator_name or "",
            "created": row.create_time.strftime("%Y-%m-%d %H:%M") if row.create_time else "",
            "modified": row.mod_time.strftime("%Y-%m-%d %H:%M") if row.mod_time else "",
        })

    msg_map = {
        "created": "节目单已创建。",
        "deleted": "节目单已删除。",
        "badinput": "日期与标题均为必填。",
        "locked": "节目单已定稿锁定，请先进入编排页解锁后再操作。",
        "rulesok": "节目单设置已保存。",
    }
    msg = msg_map.get((request.GET.get("msg") or "").strip(), "")

    base_params = []
    for key, value in (
        ("kw", kw),
        ("from", raw_from if date_from else ""),
        ("to", raw_to if date_to else ""),
        ("col", col_filter),
        ("status", status_filter),
    ):
        if value:
            base_params.append((key, value))
    filter_qs = urlencode(base_params) + ("&" if base_params else "")
    page_params = base_params + [("sort", sort_key), ("dir", sort_dir)]
    page_base = "?" + urlencode(page_params) + "&page="

    col_names = list(_col_suggestions())
    for name in column_service.column_usage().keys():
        if name and name not in col_names:
            col_names.append(name)
    return render(
        request,
        "rundown/list.html",
        {
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "page_base": page_base,
            "filter_qs": filter_qs,
            "filter_active": bool(kw or raw_from or raw_to or col_filter or status_filter),
            "kw": kw,
            "date_from": raw_from if date_from else "",
            "date_to": raw_to if date_to else "",
            "col_filter": col_filter,
            "status_filter": status_filter,
            "status_options": RUNDOWN_STATUS_OPTIONS,
            "sort_key": sort_key,
            "sort_dir": sort_dir,
            "current_sort": sort_key,
            "next_dir": "asc" if sort_dir == "desc" else "desc",
            "today": today.strftime("%Y-%m-%d"),
            "week_ago": (today - timedelta(days=6)).strftime("%Y-%m-%d"),
            "month_start": today.replace(day=1).strftime("%Y-%m-%d"),
            "output_tpls": [
                {
                    "id": t.id,
                    "name": t.name or "",
                    "type_name": type_name_map().get(t.kind, t.kind),
                    "default": t.is_default,
                }
                for t in output_templates_for(source_kinds("rundown"), "docx")
            ],
            "col_names": col_names,
            "template_options": rd_templates.profile_options(),
            "odf_available": office_pdf.available(),
            "rules": rundown_rules.get_rules(),
            "msg": msg,
        },
    )


@require_POST
@login_required
def rd_rules_save(request):
    """保存节目单日常格式规则（标题前缀与复制节目单文本）。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    before = rundown_rules.get_rules()
    after = rundown_rules.save_rules({
        "title_prefix": request.POST.get("title_prefix"),
        "text_head": request.POST.get("text_head"),
        "text_item": request.POST.get("text_item"),
    })
    if before != after:
        syslog.log_event(
            actor=request.user, category="resource",
            action="resource.rundown_rules.update",
            summary="更新节目单格式设置",
            target_type="site_setting", target_id=0,
            target_label="节目单设置",
            detail={"before": before, "after": after},
        )
    return redirect(reverse("rd_list") + "?msg=rulesok")

@require_POST
@login_required
def rd_create(request):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rdate = parse_date(request.POST.get("rdate"))
    title = (request.POST.get("title") or "").strip()[:100]
    remark = (request.POST.get("remark") or "").strip()[:255]
    colname = (request.POST.get("colname") or "").strip()[:50]
    template_code = rd_templates.valid_profile_code(request.POST.get("template_code"))
    if rdate is None or not title:
        return redirect(reverse("rd_list") + "?msg=badinput")

    now = datetime.now()
    rundown = Rundown.objects.create(
        rdate=rdate,
        title=title,
        status=Rundown.STATUS_DRAFT,
        creator_id=request.user.id,
        creator_name=request.user.username or "",
        owner_id=request.user.id,
        owner_name=(request.user.username or "")[:20],
        create_time=now,
        remark=remark,
        colname=colname,
        column=(
            column_service.get_or_create_column(colname) if colname else None
        ),
        template_code=template_code,
    )
    url = f"/rundown/{rundown.id}/edit/"
    next_url = (request.POST.get("next") or "").strip()
    if next_url.startswith("/rundown/"):
        url += "?" + urlencode({"next": next_url})
    return redirect(url)

@login_required
def rd_pick(request):
    if not rbac.has_perm(request.user, "rundown.edit"):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    from core import platforms as platform_service

    kw = (request.GET.get("kw") or "").strip()
    type_raw = (request.GET.get("platform") or request.GET.get("type") or "").strip()
    selected_platform = (
        platform_service.resolve_platform(type_raw) if type_raw else None
    )
    status_raw = (request.GET.get("status") or "").strip()
    gjdate = parse_date(request.GET.get("gj"))
    date_from = parse_date(request.GET.get("from"))
    date_to = parse_date(request.GET.get("to"))
    tag_id = to_int(request.GET.get("tag"), 0)
    col_name = (request.GET.get("col") or "").strip()[:50]
    rep_raw = (request.GET.get("rep") or "").strip()[:50]
    limit = max(10, min(100, to_int(request.GET.get("limit"), 50)))
    rd_id = to_int(request.GET.get("rd"), 0)
    from core import scope as doc_scope

    queryset = (
        Doc.objects.filter(deleted_at__isnull=True)
        .filter(doc_scope.filter_q(request.user))
        .select_related("platform")
    )
    if selected_platform:
        queryset = queryset.filter(platform_service.doc_filter(selected_platform))
    if status_raw in ("0", "1", "2"):
        queryset = queryset.filter(status=int(status_raw))
    if gjdate is not None:
        day_start = datetime.combine(gjdate, datetime.min.time())
        queryset = queryset.filter(
            play_at__gte=day_start,
            play_at__lt=day_start + timedelta(days=1),
        )
    if date_from is not None:
        queryset = queryset.filter(
            submitted_at__gte=datetime.combine(date_from, time.min)
        )
    if date_to is not None:
        queryset = queryset.filter(
            submitted_at__lt=datetime.combine(date_to + timedelta(days=1), time.min)
        )
    if tag_id > 0:
        queryset = queryset.filter(
            id__in=DocTag.objects.filter(tag_id=tag_id).values("doc_id")
        )
    if col_name:
        col_tag_ids = list(
            Tag.objects.filter(name=col_name, kind__in=(4, 3)).values_list("id", flat=True)
        )
        if col_tag_ids:
            queryset = queryset.filter(
                id__in=DocTag.objects.filter(tag_id__in=col_tag_ids).values("doc_id")
            )
        else:
            queryset = queryset.none()
    if rep_raw:
        queryset = queryset.filter(
            Q(reporter__username__icontains=rep_raw)
            | Q(
                id__in=DocReporter.objects.filter(
                    user__username__icontains=rep_raw
                ).values("doc_id")
            )
        )
    if kw:
        queryset = queryset.filter(title__icontains=kw)
    docs = list(queryset.order_by("-id")[:limit])
    doc_ids = [d.id for d in docs]

    reporters = dict(
        OAUser.objects.filter(id__in=[d.reporter_id for d in docs if d.reporter_id]).values_list("id", "username")
    )
    coops: dict[int, list[str]] = {
        doc_id: entry["names"]
        for doc_id, entry in collaborator_map(doc_ids).items()
    }
    tags_by_doc = tag_map(doc_ids)
    added = set()
    if rd_id > 0:
        added = set(
            RundownItem.objects.filter(rundown_id=rd_id, doc_id__gt=0).values_list("doc_id", flat=True)
        )
    other_map: dict[int, list[dict]] = {}
    if doc_ids:
        other_rows = (
            RundownItem.objects.filter(doc_id__in=doc_ids, rundown_id__gt=0)
            .exclude(rundown_id=rd_id)
            .values("doc_id", "rundown_id", "rundown__title", "rundown__rdate")
            .order_by("-rundown__rdate", "-rundown_id")
        )
        for row in other_rows:
            bucket = other_map.setdefault(int(row["doc_id"]), [])
            if len(bucket) < 3:
                bucket.append(
                    {
                        "id": int(row["rundown_id"]),
                        "title": row["rundown__title"] or "",
                        "rdate": row["rundown__rdate"].strftime("%Y-%m-%d")
                        if row["rundown__rdate"]
                        else "",
                    }
                )

    from core import review as review_service

    review_snapshot = review_service.load_snapshot()
    items = []
    for doc in docs:
        main_name = reporters.get(doc.reporter_id, "") or ""
        extra = coops.get(doc.id, [])
        display = "、".join([name for name in [main_name, *extra] if name])
        platform = platform_service.platform_for_doc(doc.platform)
        state = review_service.basic_state(doc, review_snapshot)
        items.append(
            {
                "id": doc.id,
                "title": doc.title or "",
                "rep": display,
                "type": platform["code"],
                "platform": platform["code"],
                "platform_name": platform["name"],
                "status": state["status"],
                "status_text": state["status_text"],
                "review_stale": state["stale"],
                "date": doc.submitted_at.strftime("%Y-%m-%d") if doc.submitted_at else "",
                "tags": tags_by_doc.get(doc.id, []),
                "added": doc.id in added,
                "other_rundowns": other_map.get(doc.id, []),
            }
        )
    return JsonResponse({"ok": True, "items": items}, json_dumps_params={"ensure_ascii": False})

@login_required
def rd_options(request):
    """“加入节目单”候选：关键字、日期范围、栏目筛选，默认最近 50 份。"""
    if not rbac.has_perm(request.user, "rundown.edit"):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    kw = (request.GET.get("kw") or "").strip()[:100]
    raw_from = (request.GET.get("from") or "").strip()
    raw_to = (request.GET.get("to") or "").strip()
    date_from = parse_date(raw_from)
    date_to = parse_date(raw_to)
    col_filter = (request.GET.get("col") or "").strip()[:50]

    queryset = Rundown.objects.all()
    if kw:
        queryset = queryset.filter(
            Q(title__icontains=kw)
            | Q(colname__icontains=kw)
            | Q(column__name__icontains=kw)
        )
    if date_from is not None:
        queryset = queryset.filter(rdate__gte=date_from)
    if date_to is not None:
        queryset = queryset.filter(rdate__lte=date_to)
    if col_filter:
        queryset = queryset.filter(column_service.rundown_column_q(col_filter))
    rundowns = list(
        queryset.select_related("column").order_by("-rdate", "-id")[:50]
    )
    counts = _item_counts([row.id for row in rundowns])
    return JsonResponse(
        {
            "ok": True,
            "columns": _col_suggestions(),
            "items": [
                {
                    "id": r.id,
                    "rdate": r.rdate.strftime("%Y-%m-%d") if r.rdate else "",
                    "title": r.title or "",
                    "colname": column_service.rundown_column_name(r),
                    "items": counts.get(r.id, 0),
                }
                for r in rundowns
            ],
        },
        json_dumps_params={"ensure_ascii": False},
    )

@require_POST
@login_required
def rd_delete(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if rundown.locked:
        return redirect(reverse("rd_list") + "?msg=locked")
    with transaction.atomic():
        RundownItem.objects.filter(rundown_id=rd_id).delete()
        Rundown.objects.filter(pk=rd_id).delete()
    next_url = (request.POST.get("next") or "").strip()
    if next_url.startswith("/rundown/"):
        sep = "&" if "?" in next_url else "?"
        return redirect(next_url + sep + "msg=deleted")
    return redirect(reverse("rd_list") + "?msg=deleted")

@require_POST
@login_required
def rd_append_docs(request):
    """把稿件库勾选的稿件批量加入指定节目单（跳过已在本单的稿件）。"""
    if not rbac.has_perm(request.user, "rundown.edit"):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    rd_id = to_int(request.POST.get("rd"), 0)
    ids = _parse_export_ids(request.POST.get("ids"))
    if rd_id <= 0:
        return JsonResponse({"ok": False, "msg": "未指定节目单"}, status=400)
    if not ids:
        return JsonResponse({"ok": False, "msg": "未选择稿件"}, status=400)
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return JsonResponse({"ok": False, "msg": "节目单不存在"}, status=404)
    if rundown.locked:
        return JsonResponse(
            {"ok": False, "locked": True, "msg": "节目单已定稿锁定，请先解锁后再编辑"},
            status=423,
            json_dumps_params={"ensure_ascii": False},
        )

    colname = column_service.rundown_column_name(rundown)
    position = (request.POST.get("position") or "end").strip()
    position = position if position in ("end", "top") else "end"
    prefix = rd_templates.title_prefix_for_rundown(rundown)
    existing = set(
        RundownItem.objects.filter(rundown_id=rd_id, doc_id__gt=0).values_list(
            "doc_id", flat=True
        )
    )
    max_sort = (
        RundownItem.objects.filter(rundown_id=rd_id).aggregate(value=Max("sortno"))["value"]
        or 0
    )
    added = 0
    duplicated = 0
    missing = 0
    from core import scope as doc_scope

    visible_ids = set(
        Doc.objects.filter(id__in=ids, deleted_at__isnull=True)
        .filter(doc_scope.filter_q(request.user))
        .values_list("id", flat=True)
    )
    pending: list[int] = []
    for doc_id in ids:
        if doc_id in existing:
            duplicated += 1
        elif doc_id not in visible_ids:
            missing += 1
        else:
            pending.append(doc_id)
    snapshots = _doc_snapshots(pending, prefix)
    now = datetime.now()
    new_items: list[RundownItem] = []
    for doc_id in pending:
        snapshot = snapshots.get(doc_id)
        if snapshot is None:
            missing += 1
            continue
        max_sort += 1
        new_items.append(RundownItem(
            rundown_id=rd_id,
            sortno=max_sort,
            item_type=0,
            doc_id=doc_id,
            colname=colname,
            title=(snapshot.get("raw_title") or snapshot["title"])[:200],
            reporter=snapshot["reporter"][:100],
            duration="",
            planned_duration_seconds=None,
            source=snapshot["source"][:100],
            remark="",
            doc_title_snapshot=(snapshot.get("raw_title") or "")[:200],
            doc_reporter_snapshot=snapshot["reporter"][:100],
            doc_source_snapshot=snapshot["source"][:100],
            doc_ver_snapshot=snapshot.get("ver"),
            doc_status_snapshot=snapshot.get("status"),
            updated_at=now,
        ))
        existing.add(doc_id)
        added += 1
    with transaction.atomic():
        if new_items:
            if position == "top":
                old_items = list(
                    RundownItem.objects.filter(rundown_id=rd_id)
                    .order_by("sortno", "id")
                    .only("id", "sortno")
                )
                for index, item in enumerate(new_items, start=1):
                    item.sortno = index
                RundownItem.objects.bulk_create(new_items)
                for offset, old in enumerate(old_items, start=len(new_items) + 1):
                    if old.sortno != offset:
                        RundownItem.objects.filter(pk=old.pk).update(sortno=offset)
            else:
                RundownItem.objects.bulk_create(new_items)
        if added:
            Rundown.objects.filter(pk=rd_id).update(
                mod_time=now, version=F("version") + 1
            )

    return JsonResponse(
        {
            "ok": True,
            "added": added,
            "duplicated": duplicated,
            "missing": missing,
            "rd": rd_id,
            "title": rundown.title or "",
        },
        json_dumps_params={"ensure_ascii": False},
    )
