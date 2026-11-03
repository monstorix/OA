"""串联单编排：编辑页、整单字段、栏目应用、条目增删改排序。

由原 rundown_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import io
import re
import zipfile
from copy import copy
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Max
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils.html import escape
from django.views.decorators.http import require_POST

from core.decorators import role_required
from core.doclist import collaborator_map, tag_map
from core.docx_export import html_to_docx
from core.http_utils import attachment_response
from core.models import Doc, OAUser, Rundown, RundownCol, RundownItem, RundownTpl
from core.siteconfig import site_name
from core.tagconfig import platform_cfg
from core.common import SAFE_FILENAME, is_editor, parse_date, to_int


from core.rd_common import COL_LABELS, EDIT_KEYS, _col_suggestions, _doc_snapshot, _duration_human, _duration_norm, _duration_sum, _editor_area_guard, _item_rows, _register_col, _template_for

@role_required()
def rd_edit(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("/rundown/")

    tpl = _template_for(rundown.tpl_id)
    rows = _item_rows(rundown)
    total_seconds, bad_count = _duration_sum(rows)
    templates = [
        {
            "id": t.id,
            "name": t.name or "",
            "scope": to_int(t.scope, 0),
        }
        for t in RundownTpl.objects.order_by("id")
    ]
    enabled = [key for key in EDIT_KEYS if key in tpl["cols"]]
    msg_map = {
        "saved": "已保存。",
        "appcol": "已把整单栏目应用到全部条目。",
        "dup": "该稿件已在单中，已跳过重复加入。",
    }
    return render(
        request,
        "rundown/edit.html",
        {
            "rd": rundown,
            "rd_date": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
            "tpl": tpl,
            "templates": templates,
            "rows": rows,
            "row_order": ",".join(str(row["id"]) for row in rows),
            "enabled_keys": enabled,
            "col_labels": COL_LABELS,
            "total_duration": _duration_human(total_seconds),
            "bad_duration": bad_count,
            "show_duration": "duration" in tpl["cols"],
            "col_names": _col_suggestions(),
            "msg": msg_map.get((request.GET.get("msg") or "").strip(), ""),
        },
    )


@require_POST
@role_required()
def rd_meta(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("/rundown/")
    title = (request.POST.get("title") or "").strip()[:100]
    if not title:
        return redirect(f"/rundown/{rd_id}/edit/")
    tpl_id = to_int(request.POST.get("tpl_id"), 0)
    if tpl_id > 0 and not RundownTpl.objects.filter(pk=tpl_id).exists():
        tpl_id = 0
    colname = (request.POST.get("colname") or "").strip()[:50]
    remark = (request.POST.get("remark") or "").strip()[:255]
    Rundown.objects.filter(pk=rd_id).update(
        title=title,
        tpl_id=tpl_id,
        colname=colname,
        remark=remark,
        mod_time=datetime.now(),
    )
    _register_col(colname)
    return redirect(f"/rundown/{rd_id}/edit/?msg=saved")


@require_POST
@role_required()
def rd_apply_col(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("/rundown/")
    if rundown.colname:
        RundownItem.objects.filter(rundown_id=rd_id).update(colname=rundown.colname)
        Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return redirect(f"/rundown/{rd_id}/edit/?msg=appcol")


@require_POST
@role_required()
def rd_add_item(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("/rundown/")
    colname = (request.POST.get("colname") or "").strip()[:50]
    title = (request.POST.get("title") or "").strip()[:200] or "（未命名）"
    reporter = (request.POST.get("reporter") or "").strip()[:100]
    duration = _duration_norm(request.POST.get("duration"))[:20]
    source = (request.POST.get("source") or "").strip()[:100]
    remark = (request.POST.get("remark") or "").strip()[:255]
    max_sort = (
        RundownItem.objects.filter(rundown_id=rd_id).aggregate(value=Max("sortno"))["value"] or 0
    )
    RundownItem.objects.create(
        rundown_id=rd_id,
        sortno=max_sort + 1,
        item_type=1,
        doc_id=None,
        colname=colname,
        title=title,
        reporter=reporter,
        duration=duration,
        source=source,
        remark=remark,
    )
    _register_col(colname)
    Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return redirect(f"/rundown/{rd_id}/edit/")


@require_POST
@role_required()
def rd_add_doc(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return JsonResponse({"ok": False, "msg": "串联单不存在"}, status=404)
    doc_id = to_int(request.POST.get("doc_id"), 0)
    if doc_id <= 0:
        return JsonResponse({"ok": False, "msg": "未指定稿件"}, status=400)
    if RundownItem.objects.filter(rundown_id=rd_id, doc_id=doc_id).exists():
        return JsonResponse({"ok": True, "dup": True})

    tpl = _template_for(rundown.tpl_id)
    snapshot = _doc_snapshot(doc_id, tpl)
    if snapshot is None:
        return JsonResponse({"ok": False, "msg": "稿件不存在"}, status=404)

    max_sort = (
        RundownItem.objects.filter(rundown_id=rd_id).aggregate(value=Max("sortno"))["value"] or 0
    )
    RundownItem.objects.create(
        rundown_id=rd_id,
        sortno=max_sort + 1,
        item_type=0,
        doc_id=doc_id,
        colname="",
        title=snapshot["title"][:200],
        reporter=snapshot["reporter"][:100],
        duration="",
        source=snapshot["source"][:100],
        remark="",
    )
    Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return JsonResponse({"ok": True, "dup": False})


@require_POST
@role_required()
def rd_delete_item(request, rd_id: int, item_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    RundownItem.objects.filter(pk=item_id, rundown_id=rd_id).delete()
    Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return redirect(f"/rundown/{rd_id}/edit/")


@require_POST
@role_required()
def rd_move_item(request, rd_id: int, item_id: int, direction: str):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    if direction not in ("up", "down"):
        return redirect(f"/rundown/{rd_id}/edit/")
    items = list(RundownItem.objects.filter(rundown_id=rd_id).order_by("sortno", "id"))
    index = next((i for i, item in enumerate(items) if item.id == item_id), -1)
    if index < 0:
        return redirect(f"/rundown/{rd_id}/edit/")
    swap_index = index - 1 if direction == "up" else index + 1
    if swap_index < 0 or swap_index >= len(items):
        return redirect(f"/rundown/{rd_id}/edit/")
    items[index], items[swap_index] = items[swap_index], items[index]
    with transaction.atomic():
        for seq, item in enumerate(items, start=1):
            RundownItem.objects.filter(pk=item.id).update(sortno=seq)
        Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return redirect(f"/rundown/{rd_id}/edit/")


@require_POST
@role_required()
def rd_item_quick_edit(request, rd_id: int):
    """打印页快速编辑：批量回写条目元数据快照，不触碰稿件主表。"""
    if not is_editor(request.user):
        return JsonResponse(
            {"ok": False, "msg": "只有编辑或管理员可以修改串联单条目"}, status=403
        )
    if not Rundown.objects.filter(pk=rd_id).exists():
        return JsonResponse({"ok": False, "msg": "串联单不存在或已被删除"}, status=404)

    count_raw = (request.POST.get("n") or "").strip()
    if not count_raw.isdigit():
        return JsonResponse({"ok": False, "msg": "未指定要保存的行"}, status=400)
    count = int(count_raw)
    if count < 1:
        return JsonResponse({"ok": False, "msg": "未指定要保存的行"}, status=400)
    if count > 200:
        return JsonResponse({"ok": False, "msg": "一次最多保存 200 条"}, status=400)

    rows = []
    for index in range(count):
        item_id = to_int(request.POST.get(f"i{index}"), 0)
        if item_id <= 0:
            return JsonResponse(
                {"ok": False, "msg": f"第 {index + 1} 行缺少条目标识，请刷新页面后重试"},
                status=400,
            )
        rows.append(
            {
                "id": item_id,
                "colname": (request.POST.get(f"c{index}") or "").strip()[:50],
                "title": (request.POST.get(f"t{index}") or "").strip()[:200] or "（未命名）",
                "reporter": (request.POST.get(f"r{index}") or "").strip()[:100],
                "duration": _duration_norm(request.POST.get(f"d{index}"))[:20],
                "source": (request.POST.get(f"s{index}") or "").strip()[:100],
                "remark": (request.POST.get(f"m{index}") or "").strip()[:255],
            }
        )

    item_ids = [row["id"] for row in rows]
    existing = set(
        RundownItem.objects.filter(rundown_id=rd_id, id__in=item_ids).values_list(
            "id", flat=True
        )
    )
    if any(item_id not in existing for item_id in item_ids):
        return JsonResponse(
            {"ok": False, "msg": "部分条目不属于该串联单，请刷新页面后重试"}, status=400
        )

    with transaction.atomic():
        for row in rows:
            RundownItem.objects.filter(pk=row["id"], rundown_id=rd_id).update(
                colname=row["colname"],
                title=row["title"],
                reporter=row["reporter"],
                duration=row["duration"],
                source=row["source"],
                remark=row["remark"],
            )
            _register_col(row["colname"])
        Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())

    return JsonResponse(
        {"ok": True, "saved": count, "fail": 0},
        json_dumps_params={"ensure_ascii": False},
    )


@require_POST
@role_required()
def rd_save_items(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("/rundown/")
    order = []
    for chunk in (request.POST.get("rowOrder") or "").split(","):
        value = to_int(chunk, 0)
        if value > 0:
            order.append(value)
    existing = set(RundownItem.objects.filter(rundown_id=rd_id).values_list("id", flat=True))
    order = [item_id for item_id in order if item_id in existing]
    if not order:
        return redirect(f"/rundown/{rd_id}/edit/?msg=saved")

    with transaction.atomic():
        for seq, item_id in enumerate(order, start=1):
            colname = (request.POST.get(f"rn_{item_id}_col") or "").strip()[:50]
            title = (request.POST.get(f"rn_{item_id}_title") or "").strip()[:200] or "（未命名）"
            reporter = (request.POST.get(f"rn_{item_id}_rep") or "").strip()[:100]
            duration = _duration_norm(request.POST.get(f"rn_{item_id}_dur"))[:20]
            source = (request.POST.get(f"rn_{item_id}_src") or "").strip()[:100]
            remark = (request.POST.get(f"rn_{item_id}_rem") or "").strip()[:255]
            RundownItem.objects.filter(pk=item_id, rundown_id=rd_id).update(
                colname=colname,
                title=title,
                reporter=reporter,
                duration=duration,
                source=source,
                remark=remark,
                sortno=seq,
            )
            _register_col(colname)
        Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return redirect(f"/rundown/{rd_id}/edit/?msg=saved")
