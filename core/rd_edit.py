"""串联单编排：编辑页、整单字段、栏目应用、条目增删改排序。

由原 rundown_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations





from datetime import datetime
from urllib.parse import urlencode




from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from django.views.decorators.http import require_POST

from core import office_pdf
from core.forms import (
    RundownAddDocForm,
    RundownItemForm,
    RundownMetaForm,
    RundownSaveItemsForm,
)



from core.common import to_int
from core.models import Doc, OAUser, Rundown, RundownItem


from core import rd_templates
from core import platforms as platform_service
from core.rd_common import (
    COL_LABELS,
    EDIT_KEYS,
    RUNDOWN_STATUS_OPTIONS,
    _col_suggestions,
    _doc_snapshot,
    _duration_human,
    _duration_seconds,
    _duration_sum,
    _editor_area_guard,
    _item_rows,
)


def _planned_seconds(raw) -> int | None:
    text = (raw or "").strip()
    if not text:
        return None
    seconds = _duration_seconds(text)
    return seconds if seconds is not None and seconds >= 0 else None


def _list_back(request) -> str:
    """列表页带入的返回地址；只接受本站串联单路径。"""
    value = (request.POST.get("next") or request.GET.get("next") or "").strip()
    return value if value.startswith("/rundown/") else ""


def _edit_redirect(rd_id: int, request, msg: str = "", focus: int = 0):
    params = []
    if msg:
        params.append(("msg", msg))
    if focus:
        params.append(("focus", str(focus)))
    back = _list_back(request)
    if back:
        params.append(("next", back))
    url = f"/rundown/{rd_id}/edit/"
    return redirect(url + ("?" + urlencode(params) if params else ""))

def _save_posted_items(request, rd_id: int) -> int:
    """先落盘 rdItemsForm 当前提交的行内编辑。

    条目的新增、移动、删除与「应用栏目」都以整表表单提交；先保存已有行，
    避免用户在多列文本框间编辑后点行尾操作时丢失未保存输入。
    """
    form = RundownSaveItemsForm(request.POST)
    if not form.is_valid():
        return 0
    existing = set(
        RundownItem.objects.filter(rundown_id=rd_id).values_list("id", flat=True)
    )
    order = [item_id for item_id in form.cleaned_data["rowOrder"] if item_id in existing]
    if not order:
        return 0
    saved = 0
    now = datetime.now()
    with transaction.atomic():
        items: list[RundownItem] = []
        for seq, item_id in enumerate(order, start=1):
            item_form = form.item_form(item_id)
            item_form.is_valid()
            values = item_form.cleaned_data
            items.append(RundownItem(
                pk=item_id,
                rundown_id=rd_id,
                colname=values["colname"],
                title=values["title"],
                reporter=values["reporter"],
                duration=values["duration"],
                planned_duration_seconds=_planned_seconds(values["duration"]),
                source=values["source"],
                remark=values["remark"],
                sortno=seq,
                updated_at=now,
            ))
            saved += 1
        if items:
            RundownItem.objects.bulk_update(
                items,
                [
                    "colname", "title", "reporter", "duration",
                    "planned_duration_seconds", "source", "remark",
                    "sortno", "updated_at",
                ],
            )
    return saved

def _save_meta_from_post(request, rd_id: int):
    """「保存全部」提交时同步保存侧栏基本信息（md_* 隐藏字段）。"""
    raw_title = request.POST.get("md_title")
    if raw_title is None:
        return
    title = (raw_title or "").strip()[:100]
    if not title:
        return
    colname = (request.POST.get("md_colname") or "").strip()[:50]
    remark = (request.POST.get("md_remark") or "").strip()[:255]
    values = {
        "title": title,
        "colname": colname,
        "remark": remark,
        "mod_time": datetime.now(),
    }
    if "md_status" in request.POST:
        status = to_int(request.POST.get("md_status"), -1)
        if status in {row[0] for row in RUNDOWN_STATUS_OPTIONS}:
            values["status"] = status
    if "md_owner_id" in request.POST:
        owner_id = to_int(request.POST.get("md_owner_id"), 0)
        owner = OAUser.objects.filter(pk=owner_id).first() if owner_id else None
        values["owner_id"] = owner.id if owner else None
        values["owner_name"] = (owner.username if owner else "")[:20]
    if "md_template_code" in request.POST:
        values["template_code"] = rd_templates.valid_profile_code(
            request.POST.get("md_template_code")
        )
    Rundown.objects.filter(pk=rd_id).update(**values)


@login_required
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
        "outset": "输出设置已保存。",
    }
    owner_options = list(
        OAUser.objects.order_by("username").values("id", "username")
    )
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
            "owner_options": owner_options,
            "status_options": RUNDOWN_STATUS_OPTIONS,
            "odf_available": office_pdf.available(),
            "msg": msg_map.get((request.GET.get("msg") or "").strip(), ""),
        },
    )

@require_POST
@login_required
def rd_meta(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    form = RundownMetaForm(request.POST)
    if not form.is_valid():
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"ok": False, "msg": "标题不能为空"}, status=400)
        return _edit_redirect(rd_id, request)
    colname = form.cleaned_data["colname"]
    values = {
        "title": form.cleaned_data["title"],
        "colname": colname,
        "remark": form.cleaned_data["remark"],
        "mod_time": datetime.now(),
    }
    if form.has_status:
        values["status"] = form.cleaned_data["status"]
        if form.cleaned_data["status"] == Rundown.STATUS_FINALIZED:
            values["finalized_at"] = datetime.now()
            values["finalized_by_name"] = (request.user.username or "")[:20]
        elif form.cleaned_data["status"] != Rundown.STATUS_FINALIZED:
            values["finalized_at"] = None
            values["finalized_by_name"] = ""
    if form.has_owner_id:
        owner = form.cleaned_data["owner"]
        values["owner_id"] = owner.id if owner is not None else None
        values["owner_name"] = (owner.username if owner is not None else "")[:20]
    # 旧表单/外部脚本不带 template_code 时不要清掉已绑定的方案。
    if form.has_template_code:
        values["template_code"] = form.cleaned_data["template_code"]
    Rundown.objects.filter(pk=rd_id).update(**values)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse(
            {
                "ok": True,
                "title": values["title"],
                "colname": colname,
                "remark": values["remark"],
            },
            json_dumps_params={"ensure_ascii": False},
        )
    return _edit_redirect(rd_id, request, "saved")

@require_POST
@login_required
def rd_apply_col(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    _save_posted_items(request, rd_id)
    colname = (
        (request.POST.get("md_colname") or request.POST.get("colname") or "").strip()[:50]
        or rundown.colname
    )
    if colname:
        RundownItem.objects.filter(rundown_id=rd_id).update(
            colname=colname, updated_at=datetime.now()
        )
        Rundown.objects.filter(pk=rd_id).update(colname=colname, mod_time=datetime.now())
    return _edit_redirect(rd_id, request, "appcol")

@require_POST
@login_required
def rd_add_item(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    _save_posted_items(request, rd_id)
    form = RundownItemForm(request.POST)
    form.is_valid()
    data = form.cleaned_data
    colname = data["colname"]
    max_sort = (
        RundownItem.objects.filter(rundown_id=rd_id).aggregate(value=Max("sortno"))["value"] or 0
    )
    now = datetime.now()
    item = RundownItem.objects.create(
        rundown_id=rd_id,
        sortno=max_sort + 1,
        item_type=1,
        doc_id=None,
        colname=colname,
        title=data["title"],
        reporter=data["reporter"],
        duration=data["duration"],
        planned_duration_seconds=_planned_seconds(data["duration"]),
        source=data["source"],
        remark=data["remark"],
        updated_at=now,
    )
    Rundown.objects.filter(pk=rd_id).update(mod_time=now)
    return _edit_redirect(rd_id, request, focus=item.id)

@require_POST
@login_required
def rd_add_doc(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return JsonResponse({"ok": False, "msg": "串联单不存在"}, status=404)
    form = RundownAddDocForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"ok": False, "msg": form.first_error}, status=400)
    doc_id = form.cleaned_data["doc_id"]
    existing = RundownItem.objects.filter(rundown_id=rd_id, doc_id=doc_id).first()
    if existing:
        return JsonResponse(
            {
                "ok": True,
                "dup": True,
                "rundown": {
                    "id": rundown.id,
                    "rdate": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
                    "title": rundown.title or "未命名串联单",
                    "colname": existing.colname or rundown.colname or "",
                    "sortno": existing.sortno,
                    "url": reverse("rd_edit", args=[rundown.id]),
                },
            },
            json_dumps_params={"ensure_ascii": False},
        )

    prefix = rd_templates.title_prefix_for_rundown(rundown)
    from core import scope as doc_scope

    visible = (
        Doc.objects.filter(pk=doc_id, deleted_at__isnull=True)
        .filter(doc_scope.filter_q(request.user)).exists()
    )
    snapshot = _doc_snapshot(doc_id, prefix) if visible else None
    if snapshot is None:
        return JsonResponse({"ok": False, "msg": "稿件不存在"}, status=404)

    max_sort = (
        RundownItem.objects.filter(rundown_id=rd_id).aggregate(value=Max("sortno"))["value"] or 0
    )
    now = datetime.now()
    item = RundownItem.objects.create(
        rundown_id=rd_id,
        sortno=max_sort + 1,
        item_type=0,
        doc_id=doc_id,
        colname="",
        title=(snapshot.get("raw_title") or snapshot["title"])[:200],
        reporter=snapshot["reporter"][:100],
        duration="",
        planned_duration_seconds=None,
        source=snapshot["source"][:100],
        remark="",
        updated_at=now,
    )
    Rundown.objects.filter(pk=rd_id).update(mod_time=now)
    return JsonResponse(
        {
            "ok": True,
            "dup": False,
            "rundown": {
                "id": rundown.id,
                "rdate": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
                "title": rundown.title or "未命名串联单",
                "colname": item.colname or rundown.colname or "",
                "sortno": item.sortno,
                "url": reverse("rd_edit", args=[rundown.id]),
            },
        },
        json_dumps_params={"ensure_ascii": False},
    )

@require_POST
@login_required
def rd_delete_item(request, rd_id: int, item_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    _save_posted_items(request, rd_id)
    RundownItem.objects.filter(pk=item_id, rundown_id=rd_id).delete()
    Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return _edit_redirect(rd_id, request)

@require_POST
@login_required
def rd_move_item(request, rd_id: int, item_id: int, direction: str):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    if direction not in ("up", "down"):
        return _edit_redirect(rd_id, request)
    _save_posted_items(request, rd_id)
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
    return _edit_redirect(rd_id, request, focus=item_id)


@require_POST
@login_required
def rd_output_settings(request, rd_id: int):
    """仅保存输出设置（模板方案）；从编排主表单剥离。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    code = rd_templates.valid_profile_code(request.POST.get("template_code"))
    Rundown.objects.filter(pk=rd_id).update(
        template_code=code, mod_time=datetime.now()
    )
    return _edit_redirect(rd_id, request, "outset")


@require_POST
@login_required
def rd_save_items(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    saved = _save_posted_items(request, rd_id)
    _save_meta_from_post(request, rd_id)
    if not saved and not request.POST.get("md_title"):
        return _edit_redirect(rd_id, request, "saved")
    Rundown.objects.filter(pk=rd_id).update(mod_time=datetime.now())
    return _edit_redirect(rd_id, request, "saved")
