"""串联单编排：编辑页、整单字段、栏目应用、条目增删改排序。

由原 rundown_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations





from datetime import datetime
from urllib.parse import urlencode




from django.db import transaction
from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from django.views.decorators.http import require_POST

from core import office_pdf
from core.decorators import role_required



from core.models import Rundown, RundownItem


from core.common import to_int

from core import rd_templates
from core import platforms as platform_service
from core.rd_common import COL_LABELS, EDIT_KEYS, _col_suggestions, _doc_snapshot, _duration_human, _duration_norm, _duration_sum, _editor_area_guard, _item_rows, _register_col


def _list_back(request) -> str:
    """列表页带入的返回地址；只接受本站串联单路径。"""
    value = (request.POST.get("next") or request.GET.get("next") or "").strip()
    return value if value.startswith("/rundown/") else ""


def _edit_redirect(rd_id: int, request, msg: str = ""):
    params = []
    if msg:
        params.append(("msg", msg))
    back = _list_back(request)
    if back:
        params.append(("next", back))
    url = f"/rundown/{rd_id}/edit/"
    return redirect(url + ("?" + urlencode(params) if params else ""))


@role_required()
def rd_edit(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")

    rows = _item_rows(rundown)
    list_url = _list_back(request) or reverse("rd_list")
    total_seconds, bad_count = _duration_sum(rows)
    enabled = list(EDIT_KEYS)
    template_options = rd_templates.profile_options()
    effective_template = rd_templates.profile_code_for(rundown)
    effective_template_name = next(
        (row.name for row in template_options if row.code == effective_template),
        effective_template,
    )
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
            "list_url": list_url,
            "rows": rows,
            "row_order": ",".join(str(row["id"]) for row in rows),
            "enabled_keys": enabled,
            "col_labels": COL_LABELS,
            "total_duration": _duration_human(total_seconds),
            "bad_duration": bad_count,
            "show_duration": True,
            "col_names": _col_suggestions(),
            "template_options": template_options,
            "platform_options": platform_service.choices(),
            "effective_template": effective_template,
            "effective_template_name": effective_template_name,
            "odf_available": office_pdf.available(),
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
        return redirect("rd_list")
    title = (request.POST.get("title") or "").strip()[:100]
    if not title:
        return _edit_redirect(rd_id, request)
    colname = (request.POST.get("colname") or "").strip()[:50]
    remark = (request.POST.get("remark") or "").strip()[:255]
    values = {
        "title": title,
        "colname": colname,
        "remark": remark,
        "mod_time": datetime.now(),
    }
    # 旧表单/外部脚本不带 template_code 时不要清掉已绑定的方案。
    if "template_code" in request.POST:
        values["template_code"] = rd_templates.valid_profile_code(
            request.POST.get("template_code"))
    Rundown.objects.filter(pk=rd_id).update(**values)
    _register_col(colname)
    return _edit_redirect(rd_id, request, "saved")

@require_POST
@role_required()
def rd_apply_col(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if rundown.colname:
        RundownItem.objects.filter(rundown_id=rd_id).update(colname=rundown.colname)
        Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return _edit_redirect(rd_id, request, "appcol")

@require_POST
@role_required()
def rd_add_item(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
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
    return _edit_redirect(rd_id, request)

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

    prefix = rd_templates.title_prefix_for_rundown(rundown)
    snapshot = _doc_snapshot(doc_id, prefix)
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
    return _edit_redirect(rd_id, request)

@require_POST
@role_required()
def rd_move_item(request, rd_id: int, item_id: int, direction: str):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    if direction not in ("up", "down"):
        return _edit_redirect(rd_id, request)
    items = list(RundownItem.objects.filter(rundown_id=rd_id).order_by("sortno", "id"))
    index = next((i for i, item in enumerate(items) if item.id == item_id), -1)
    if index < 0:
        return _edit_redirect(rd_id, request)
    swap_index = index - 1 if direction == "up" else index + 1
    if swap_index < 0 or swap_index >= len(items):
        return _edit_redirect(rd_id, request)
    items[index], items[swap_index] = items[swap_index], items[index]
    with transaction.atomic():
        for seq, item in enumerate(items, start=1):
            RundownItem.objects.filter(pk=item.id).update(sortno=seq)
        Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return _edit_redirect(rd_id, request)


@require_POST
@role_required()
def rd_save_items(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    order = []
    for chunk in (request.POST.get("rowOrder") or "").split(","):
        value = to_int(chunk, 0)
        if value > 0:
            order.append(value)
    existing = set(RundownItem.objects.filter(rundown_id=rd_id).values_list("id", flat=True))
    order = [item_id for item_id in order if item_id in existing]
    if not order:
        return _edit_redirect(rd_id, request, "saved")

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
    return _edit_redirect(rd_id, request, "saved")
