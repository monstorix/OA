"""串联单列表：列表筛选、新建、挑稿件、选项、删除、追加稿件。

由原 rundown_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations





from datetime import date, datetime




from django.db import transaction
from django.db.models import Count, Max
from django.http import JsonResponse
from django.shortcuts import redirect, render

from django.views.decorators.http import require_POST

from core.decorators import role_required
from core.doclist import collaborator_map


from core.formtypes import source_kinds, type_name_map
from core.models import Doc, OAUser, Rundown, RundownItem, RundownTpl
from core.output.templates import output_templates_for


from core.common import is_editor, parse_date, to_int

from core.formtypes import title_prefix_for
from core.rd_common import _col_suggestions, _doc_snapshot, _editor_area_guard, _parse_export_ids, _register_col, _shift_day

@role_required()
def rd_list(request):
    denied = _editor_area_guard(request)
    if denied:
        return denied

    today = date.today()
    target = parse_date(request.GET.get("rd")) or today
    sort_key = (request.GET.get("sort") or "").strip()
    sort_dir = (request.GET.get("dir") or "").strip()
    if sort_key not in ("id", "title", "colname", "items"):
        sort_key = ""
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"

    rundowns = list(Rundown.objects.filter(rdate=target))
    counts = {}
    if rundowns:
        for row in (
            RundownItem.objects.filter(rundown_id__in=[r.id for r in rundowns])
            .values("rundown_id")
            .annotate(cnt=Count("id"))
        ):
            counts[row["rundown_id"]] = row["cnt"]

    if sort_key == "title":
        rundowns.sort(key=lambda r: ((r.title or ""), r.id), reverse=sort_dir == "desc")
    elif sort_key == "colname":
        rundowns.sort(key=lambda r: ((r.colname or ""), r.id), reverse=sort_dir == "desc")
    elif sort_key == "items":
        rundowns.sort(key=lambda r: (counts.get(r.id, 0), r.id), reverse=sort_dir == "desc")
    else:
        rundowns.sort(key=lambda r: r.id, reverse=True)
    rundowns = rundowns[:100]

    tpl_names = dict(RundownTpl.objects.values_list("id", "name"))
    rows = [
        {
            "id": r.id,
            "date": r.rdate.strftime("%Y-%m-%d") if r.rdate else "",
            "title": r.title or "",
            "colname": r.colname or "",
            "tpl_name": tpl_names.get(r.tpl_id, ""),
            "items": counts.get(r.id, 0),
            "creator": r.creator_name or "",
            "created": r.create_time.strftime("%Y-%m-%d %H:%M") if r.create_time else "",
        }
        for r in rundowns
    ]

    templates = [
        {
            "id": t.id,
            "name": t.name or "",
            "scope": to_int(t.scope, 0),
            "scope_label": {1: "标准稿件", 2: "新媒体"}.get(to_int(t.scope, 0), "通用"),
            "defcol": t.defcol or "",
        }
        for t in RundownTpl.objects.order_by("id")
    ]

    msg_map = {
        "created": "串联单已创建。",
        "deleted": "串联单已删除。",
        "badinput": "日期与标题均为必填。",
    }
    msg = msg_map.get((request.GET.get("msg") or "").strip(), "")
    prev_day = _shift_day(target, -1)
    next_day = _shift_day(target, 1)
    today_str = today.strftime("%Y-%m-%d")
    target_str = target.strftime("%Y-%m-%d")

    return render(
        request,
        "rundown/list.html",
        {
            "rows": rows,
            "target": target_str,
            "today": today_str,
            "prev_day": prev_day.strftime("%Y-%m-%d"),
            "next_day": next_day.strftime("%Y-%m-%d"),
            "sort_key": sort_key,
            "sort_dir": sort_dir,
            "current_sort": sort_key or "id",
            "next_dir": "asc" if sort_dir == "desc" else "desc",
            "templates": templates,
            "output_tpls": [
                {
                    "id": t.id,
                    "name": t.name or "",
                    "type_name": type_name_map().get(t.kind, t.kind),
                    "default": t.is_default,
                }
                for t in output_templates_for(source_kinds("rundown"), "docx")
            ],
            "col_names": _col_suggestions(),
            "msg": msg,
        },
    )

@require_POST
@role_required()
def rd_create(request):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rdate = parse_date(request.POST.get("rdate"))
    title = (request.POST.get("title") or "").strip()[:100]
    remark = (request.POST.get("remark") or "").strip()[:255]
    tpl_id = to_int(request.POST.get("tpl_id"), 0)
    colname = (request.POST.get("colname") or "").strip()[:50]
    if rdate is None or not title:
        return redirect(f"/rundown/?rd={request.POST.get('rdate') or ''}&msg=badinput")

    if tpl_id > 0 and not RundownTpl.objects.filter(pk=tpl_id).exists():
        tpl_id = 0
    if not colname and tpl_id > 0:
        colname = (RundownTpl.objects.filter(pk=tpl_id).values_list("defcol", flat=True).first() or "")[:50]

    rundown = Rundown.objects.create(
        rdate=rdate,
        title=title,
        tpl_id=tpl_id,
        status=0,
        creator_id=request.user.id,
        creator_name=request.user.username or "",
        create_time=datetime.now(),
        remark=remark,
        colname=colname,
    )
    _register_col(colname)
    return redirect(f"/rundown/{rundown.id}/edit/")

@role_required()
def rd_pick(request):
    if not is_editor(request.user):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    kw = (request.GET.get("kw") or "").strip()
    type_raw = (request.GET.get("type") or "").strip()
    status_raw = (request.GET.get("status") or "").strip()
    gjdate = parse_date(request.GET.get("gj"))
    rd_id = to_int(request.GET.get("rd"), 0)
    queryset = Doc.objects.all()
    if type_raw in ("0", "1"):
        queryset = queryset.filter(type=int(type_raw))
    if status_raw in ("0", "1", "2"):
        queryset = queryset.filter(status=int(status_raw))
    if gjdate is not None:
        queryset = queryset.filter(gjdata__date=gjdate)
    if kw:
        queryset = queryset.filter(DocTitle__icontains=kw)
    docs = list(queryset.order_by("-id")[:20])
    doc_ids = [d.id for d in docs]

    reporters = dict(
        OAUser.objects.filter(id__in=[d.Reporter for d in docs if d.Reporter]).values_list("id", "username")
    )
    coops: dict[int, list[str]] = {
        doc_id: entry["names"]
        for doc_id, entry in collaborator_map(doc_ids).items()
    }
    added = set()
    if rd_id > 0:
        added = set(
            RundownItem.objects.filter(rundown_id=rd_id, doc_id__gt=0).values_list("doc_id", flat=True)
        )

    items = []
    for doc in docs:
        main_name = reporters.get(doc.Reporter, "") or ""
        extra = coops.get(doc.id, [])
        display = "、".join([name for name in [main_name, *extra] if name])
        items.append(
            {
                "id": doc.id,
                "title": doc.DocTitle or "",
                "rep": display,
                "type": 1 if to_int(doc.type, 0) == 1 else 0,
                "status": to_int(doc.status, 0),
                "date": doc.DocData.strftime("%Y-%m-%d") if doc.DocData else "",
                "added": doc.id in added,
            }
        )
    return JsonResponse({"ok": True, "items": items}, json_dumps_params={"ensure_ascii": False})

@role_required()
def rd_options(request):
    """按播出日期返回可选串联单，供稿件库批量“加入串联单”使用。"""
    if not is_editor(request.user):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    target = parse_date(request.GET.get("rd")) or date.today()
    rundowns = list(Rundown.objects.filter(rdate=target).order_by("id"))
    counts: dict[int, int] = {}
    if rundowns:
        for row in (
            RundownItem.objects.filter(rundown_id__in=[r.id for r in rundowns])
            .values("rundown_id")
            .annotate(cnt=Count("id"))
        ):
            counts[row["rundown_id"]] = row["cnt"]
    return JsonResponse(
        {
            "ok": True,
            "date": target.strftime("%Y-%m-%d"),
            "items": [
                {
                    "id": r.id,
                    "title": r.title or "",
                    "colname": r.colname or "",
                    "items": counts.get(r.id, 0),
                }
                for r in rundowns
            ],
        },
        json_dumps_params={"ensure_ascii": False},
    )

@require_POST
@role_required()
def rd_delete(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    target = rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else ""
    with transaction.atomic():
        RundownItem.objects.filter(rundown_id=rd_id).delete()
        Rundown.objects.filter(pk=rd_id).delete()
    return redirect(f"/rundown/?rd={target}&msg=deleted")

@require_POST
@role_required()
def rd_append_docs(request):
    """把稿件库勾选的稿件批量加入指定串联单（跳过已在本单的稿件）。"""
    if not is_editor(request.user):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    rd_id = to_int(request.POST.get("rd"), 0)
    ids = _parse_export_ids(request.POST.get("ids"))
    if rd_id <= 0:
        return JsonResponse({"ok": False, "msg": "未指定串联单"}, status=400)
    if not ids:
        return JsonResponse({"ok": False, "msg": "未选择稿件"}, status=400)
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return JsonResponse({"ok": False, "msg": "串联单不存在"}, status=404)

    prefix = title_prefix_for("rundown")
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
    with transaction.atomic():
        for doc_id in ids:
            if doc_id in existing:
                duplicated += 1
                continue
            snapshot = _doc_snapshot(doc_id, prefix)
            if snapshot is None:
                missing += 1
                continue
            max_sort += 1
            RundownItem.objects.create(
                rundown_id=rd_id,
                sortno=max_sort,
                item_type=0,
                doc_id=doc_id,
                colname="",
                title=snapshot["title"][:200],
                reporter=snapshot["reporter"][:100],
                duration="",
                source=snapshot["source"][:100],
                remark="",
            )
            existing.add(doc_id)
            added += 1
        if added:
            Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())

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
