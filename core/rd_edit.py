"""串联单编排：编辑页、整单字段、栏目应用、条目增删改排序。

由原 rundown_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations





from datetime import datetime
from urllib.parse import urlencode




from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import F, Max
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from django.views.decorators.http import require_POST

from core import columns as column_service
from core import office_pdf
from core.forms import (
    RundownAddDocForm,
    RundownItemForm,
    RundownMetaForm,
    RundownSaveItemsForm,
)



from core.common import to_int
from core.models import (
    Doc, OAUser, Rundown, RundownItem, RundownSnapshot, Tag,
)


from core import rd_snapshots, rd_templates, syslog
from core import platforms as platform_service
from core.rd_common import (
    COL_LABELS,
    EDIT_KEYS,
    RUNDOWN_STATUS_OPTIONS,
    _col_suggestions,
    _doc_live_map,
    _doc_snapshot,
    _doc_snapshots,
    _duration_human,
    _duration_seconds,
    _duration_sum,
    _editor_area_guard,
    _item_rows,
    _parse_export_ids,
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


def _posted_version(request):
    """表单携带的整单版本号；旧脚本/外部调用不带时返回 None（不做冲突校验）。"""
    raw = request.POST.get("rd_version")
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    return to_int(text, -1)


def _version_conflict(request, rundown: Rundown) -> bool:
    posted = _posted_version(request)
    return posted is not None and posted != int(rundown.version or 0)


def _bump_version(rd_id: int, now: datetime | None = None):
    now = now or datetime.now()
    Rundown.objects.filter(pk=rd_id).update(
        mod_time=now, version=F("version") + 1
    )
    return int(
        Rundown.objects.filter(pk=rd_id).values_list("version", flat=True).first() or 0
    )


def _locked_redirect(rd_id: int, request):
    return _edit_redirect(rd_id, request, "locked")


def _locked_json(rundown: Rundown):
    return JsonResponse(
        {
            "ok": False,
            "locked": True,
            "msg": "节目单已定稿锁定，请先解锁后再编辑",
            "version": rundown.version,
        },
        status=423,
        json_dumps_params={"ensure_ascii": False},
    )


def _sync_item_from_doc(item: RundownItem, live: dict, *, force_title: bool = False) -> bool:
    """把稿件当前信息同步到条目；人工改过的标题/记者/来源保留。

    ``force_title`` 为真时用稿件当前标题覆盖人工标题（「恢复稿件标题」）。
    返回是否有字段发生变化；快照字段始终更新为稿件当前值，便于下一次检测。
    """
    old_title_snap = item.doc_title_snapshot or ""
    old_reporter_snap = item.doc_reporter_snapshot or ""
    old_source_snap = item.doc_source_snapshot or ""
    title_manual = (
        False if force_title
        else bool(old_title_snap) and (item.title or "") != old_title_snap
    )
    reporter_manual = bool(old_reporter_snap) and (item.reporter or "") != old_reporter_snap
    source_manual = bool(old_source_snap) and (item.source or "") != old_source_snap
    live_title = (live.get("title") or "")[:200]
    live_reporter = (live.get("reporter") or "")[:100]
    live_source = (live.get("source") or "")[:100]
    changed = False
    if not title_manual and (item.title or "") != live_title:
        item.title = live_title
        changed = True
    if not reporter_manual and (item.reporter or "") != live_reporter:
        item.reporter = live_reporter
        changed = True
    if not source_manual and (item.source or "") != live_source:
        item.source = live_source
        changed = True
    snapshot_values = {
        "doc_title_snapshot": live_title,
        "doc_reporter_snapshot": live_reporter,
        "doc_source_snapshot": live_source,
        "doc_ver_snapshot": live.get("ver"),
        "doc_status_snapshot": live.get("status"),
    }
    for field, value in snapshot_values.items():
        if getattr(item, field) != value:
            setattr(item, field, value)
            changed = True
    if changed:
        item.updated_at = datetime.now()
    return changed


def _doc_item_from_snapshot(rd_id: int, doc_id: int, snapshot: dict, sortno: int,
                            now: datetime, colname: str = "") -> RundownItem:
    """由稿件快照构造入单条目（含快照字段，供后续变更检测）。"""
    return RundownItem(
        rundown_id=rd_id,
        sortno=sortno,
        item_type=0,
        doc_id=doc_id,
        colname=colname,
        title=(snapshot.get("raw_title") or snapshot["title"])[:200],
        reporter=(snapshot.get("reporter") or "")[:100],
        duration="",
        planned_duration_seconds=None,
        source=(snapshot.get("source") or "")[:100],
        remark="",
        doc_title_snapshot=(snapshot.get("raw_title") or "")[:200],
        doc_reporter_snapshot=(snapshot.get("reporter") or "")[:100],
        doc_source_snapshot=(snapshot.get("source") or "")[:100],
        doc_ver_snapshot=snapshot.get("ver"),
        doc_status_snapshot=snapshot.get("status"),
        updated_at=now,
    )

def _save_posted_items(request, rd_id: int) -> int:
    """先落盘 rdItemsForm 当前提交的行内编辑。

    条目的新增、移动、删除与「应用栏目」都以整表表单提交；先保存已有行，
    避免用户在多列文本框间编辑后点行尾操作时丢失未保存输入。
    """
    form = RundownSaveItemsForm(request.POST)
    if not form.is_valid():
        return 0
    existing_rows = {
        row["id"]: row
        for row in RundownItem.objects.filter(rundown_id=rd_id).values(
            "id", "source", "remark"
        )
    }
    order = [
        item_id for item_id in form.cleaned_data["rowOrder"]
        if item_id in existing_rows
    ]
    if not order:
        return 0
    saved = 0
    now = datetime.now()
    with transaction.atomic():
        items: list[RundownItem] = []
        posted_columns: dict[int, tuple[str, list[str]]] = {}
        for seq, item_id in enumerate(order, start=1):
            item_form = form.item_form(item_id)
            item_form.is_valid()
            values = item_form.cleaned_data
            old = existing_rows.get(item_id) or {}
            # 来源/备注已从编单主表移出，提交未携带时保留原值，避免误清空
            source = (
                values["source"] if f"rn_{item_id}_src" in request.POST
                else old.get("source", "")
            )
            remark = (
                values["remark"] if f"rn_{item_id}_rem" in request.POST
                else old.get("remark", "")
            )
            # 主栏目：留空即清空条目栏目（读取时未设才回落整单默认，不写回对象）
            primary = (values["colname"] or "").strip()[:50]
            add_cols = [
                c.strip()[:50]
                for c in request.POST.getlist(f"rn_{item_id}_addcol")
                if (c or "").strip()
            ]
            if f"rn_{item_id}_col" in request.POST or f"rn_{item_id}_addcol" in request.POST:
                posted_columns[item_id] = (primary, add_cols)
            items.append(RundownItem(
                pk=item_id,
                rundown_id=rd_id,
                colname=primary,
                title=values["title"],
                reporter=values["reporter"],
                duration=values["duration"],
                planned_duration_seconds=_planned_seconds(values["duration"]),
                source=source,
                remark=remark,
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
        for item in items:
            spec = posted_columns.get(item.pk)
            if spec is None:
                continue
            primary, add_cols = spec
            names = ([primary] if primary else []) + add_cols
            column_service.set_item_columns(item, names, primary=primary)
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
        "default_column": column_service.get_or_create_column(colname) if colname else None,
        "remark": remark,
        "mod_time": datetime.now(),
    }
    if "md_status" in request.POST:
        status = to_int(request.POST.get("md_status"), -1)
        if status in {row[0] for row in RUNDOWN_STATUS_OPTIONS}:
            values["status"] = status
            if status in (Rundown.STATUS_DRAFT, Rundown.STATUS_EDITING):
                values["finalized_at"] = None
                values["finalized_by_name"] = ""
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
    doc_ids = [
        row["doc_id"] for row in rows
        if row["item_type"] == 0 and row["doc_id"]
    ]
    live_map = _doc_live_map(doc_ids) if doc_ids else {}
    doc_changed_count = 0
    for row in rows:
        row["effective_colname"] = (
            row["colname"] or rundown.colname or ""
        ).strip() or "未设栏目"
        row["doc_changed"] = False
        row["doc_deleted"] = False
        row["title_edited"] = False
        row["reporter_edited"] = False
        row["source_edited"] = False
        row["doc_status_text"] = ""
        row["doc_live_title"] = ""
        row["doc_live_reporter"] = ""
        row["doc_live_source"] = ""
        if row["item_type"] == 0 and row["doc_id"]:
            live = live_map.get(row["doc_id"])
            snap_title = row["doc_title_snapshot"] or ""
            snap_reporter = row["doc_reporter_snapshot"] or ""
            snap_source = row["doc_source_snapshot"] or ""
            snap_status = row["doc_status_snapshot"]
            row["title_edited"] = (row["title"] or "") != snap_title
            row["reporter_edited"] = (row["reporter"] or "") != snap_reporter
            row["source_edited"] = (row["source"] or "") != snap_source
            if live is None or live["deleted"]:
                row["doc_deleted"] = True
            else:
                row["doc_live_title"] = live["title"]
                row["doc_live_reporter"] = live["reporter"]
                row["doc_live_source"] = live["source"]
                row["doc_status_text"] = live["status_text"] + (
                    "（审后已改稿）" if live["review_stale"] else ""
                )
                row["doc_changed"] = (
                    live["title"] != snap_title
                    or live["reporter"] != snap_reporter
                    or live["source"] != snap_source
                    or (snap_status is not None and live["status"] != snap_status)
                )
                if row["doc_changed"]:
                    doc_changed_count += 1

    col_names = _col_suggestions()
    # 停用栏目的历史使用值仍要能显示/保留：把本单已用到的名字并入下拉
    used_cols = {(rundown.colname or "").strip()}
    for row in rows:
        used_cols.update(name for name in (row.get("colnames") or []) if name)
        if row.get("colname"):
            used_cols.add(row["colname"])
    for name in sorted(used_cols - set(col_names)):
        if name and name != "未设栏目":
            col_names.append(name)
    group_mode = (request.GET.get("group") or "").strip() == "1"
    row_groups = []
    for row in rows:
        row["group_head"] = False
        row["duration_bad"] = (
            row["planned_duration_seconds"] is None
            and bool((row["duration"] or "").strip())
            and _duration_seconds(row["duration"]) < 0
        )
    if group_mode:
        col_order = {name: index for index, name in enumerate(col_names)}
        buckets: dict[str, list[dict]] = {}
        for row in rows:
            buckets.setdefault(row["effective_colname"], []).append(row)
        ordered_names = sorted(
            buckets.keys(),
            key=lambda name: (
                1 if name == "未设栏目" else 0,
                col_order.get(name, len(col_order)),
                name,
            ),
        )
        row_groups = [
            {"name": name, "rows": buckets[name], "count": len(buckets[name])}
            for name in ordered_names
        ]
        ordered_rows: list[dict] = []
        for group in row_groups:
            for index, row in enumerate(group["rows"]):
                row["group_head"] = index == 0
                row["group_name"] = group["name"]
                row["group_count"] = group["count"]
                ordered_rows.append(row)
        rows = ordered_rows
    # 分组只是视图排序，提交仍按原平铺顺序保存，避免查看分组时意外改动条目顺序
    row_order = ",".join(str(row["id"]) for row in sorted(rows, key=lambda r: r["sortno"]))
    base_edit_url = reverse("rd_edit", args=[rd_id])
    toggle_params = [
        (key, value) for key, value in request.GET.items()
        if key not in ("group", "msg", "focus")
    ]
    if not group_mode:
        toggle_params.append(("group", "1"))
    group_toggle_url = base_edit_url + (
        "?" + urlencode(toggle_params) if toggle_params else ""
    )

    list_url = _list_back(request) or reverse("rd_list")
    total_seconds, bad_count = _duration_sum(rows)
    enabled = list(EDIT_KEYS)
    template_options = rd_templates.profile_options()
    effective_template = rd_templates.profile_code_for(rundown)
    effective_template_name = next(
        (row.name for row in template_options if row.code == effective_template),
        effective_template,
    )
    msg_code = (request.GET.get("msg") or "").strip()
    msg_map = {
        "saved": "已保存。",
        "appcol": "已把栏目应用到所选条目。",
        "dup": "该稿件已在节目单中，已跳过重复加入。",
        "outset": "打印样式已保存。",
        "synced": "已同步该条目的稿件信息。",
        "syncedall": "已同步有变更的稿件条目。",
        "syncsame": "条目已与稿件保持一致，无需同步。",
        "docmissing": "稿件已删除或不在可见范围内，无法同步。",
        "extra": "打印补充信息已保存。",
        "locked": "节目单已定稿锁定，请先解锁后再编辑。",
        "unlocked": "已解锁编辑，请谨慎修改并注意留痕。",
        "relocked": "已重新锁定节目单。",
        "snapcreated": "已保存当前版本。",
        "finalized": "已定稿并锁定，并保存历史版本。",
        "conflict": "节目单已被他人修改，本次未保存。请刷新页面后重新编辑。",
        "replayed": "已重播到目标节目单。",
    }
    owner_options = list(
        OAUser.objects.order_by("username").values("id", "username")
    )
    status_map = {
        value: {"label": label, "tone": tone, "icon": icon}
        for value, label, tone, icon in RUNDOWN_STATUS_OPTIONS
    }
    current_status = status_map.get(int(rundown.status or 0), status_map[0])
    current_status_value = int(rundown.status or 0)
    if rundown.locked:
        status_options = [
            opt for opt in RUNDOWN_STATUS_OPTIONS
            if opt[0] >= 2 or opt[0] == current_status_value
        ]
    else:
        status_options = [
            opt for opt in RUNDOWN_STATUS_OPTIONS
            if opt[0] <= 1
        ]
    pick_tag_rows = list(
        Tag.objects.filter(kind__in=(2, 3, 4))
        .order_by("kind", "id")
        .only("id", "name", "kind")
    )
    snapshots = list(
        RundownSnapshot.objects.filter(rundown_id=rd_id).order_by("-id")[:30]
    )
    snapshot_rows = [
        {
            "id": snap.id,
            "kind": snap.kind,
            "kind_label": rd_snapshots.KIND_LABELS.get(snap.kind, snap.kind),
            "version": snap.version,
            "created_at": snap.created_at.strftime("%Y-%m-%d %H:%M")
            if snap.created_at
            else "",
            "created_by_name": snap.created_by_name or "",
            "note": snap.note or "",
        }
        for snap in snapshots
    ]
    replay_targets = [
        {
            "id": other.id,
            "label": "%s %s" % (
                other.rdate.strftime("%m-%d") if other.rdate else "",
                other.title or "未命名节目单",
            ),
        }
        for other in Rundown.objects.exclude(pk=rd_id).order_by("-rdate", "-id")[:80]
    ]
    return render(
        request,
        "rundown/edit.html",
        {
            "rd": rundown,
            "replay_targets": replay_targets,
            "rd_date": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
            "list_url": list_url,
            "rows": rows,
            "row_groups": row_groups,
            "group_mode": group_mode,
            "group_toggle_url": group_toggle_url,
            "doc_changed_count": doc_changed_count,
            "row_order": row_order,
            "enabled_keys": enabled,
            "column_count": len(enabled) + 2,
            "col_labels": COL_LABELS,
            "total_duration": _duration_human(total_seconds),
            "bad_duration": bad_count,
            "show_duration": True,
            "col_names": col_names,
            "template_options": template_options,
            "platform_options": platform_service.choices(),
            "effective_template": effective_template,
            "effective_template_name": effective_template_name,
            "owner_options": owner_options,
            "status_options": status_options,
            "status_label": current_status["label"],
            "status_tone": current_status["tone"],
            "status_icon": current_status["icon"],
            "snapshots": snapshot_rows,
            "latest_snapshot_id": snapshot_rows[0]["id"] if snapshot_rows else 0,
            "pick_type_tags": [t for t in pick_tag_rows if t.kind == 2],
            "pick_column_tags": [t for t in pick_tag_rows if t.kind == 4],
            "pick_special_tags": [t for t in pick_tag_rows if t.kind == 3],
            "odf_available": office_pdf.available(),
            "msg": msg_map.get(msg_code, ""),
            "msg_tone": "danger" if msg_code == "conflict" else "success",
            "msg_icon": "bi-exclamation-triangle" if msg_code == "conflict" else "bi-check-circle",
            "msg_auto": 0 if msg_code == "conflict" else 5000,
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
    if _version_conflict(request, rundown):
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse(
                {
                    "ok": False,
                    "conflict": True,
                    "msg": "节目单已被他人修改，请刷新页面后重试",
                    "version": rundown.version,
                },
                status=409,
                json_dumps_params={"ensure_ascii": False},
            )
        return _edit_redirect(rd_id, request, "conflict")
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    colname = form.cleaned_data["colname"]
    now = datetime.now()
    new_status = (
        form.cleaned_data["status"] if form.has_status
        else int(rundown.status or 0)
    )
    owner_obj = form.cleaned_data["owner"] if form.has_owner_id else None
    if rundown.locked:
        content_changed = (
            form.cleaned_data["title"] != (rundown.title or "")
            or colname != (rundown.colname or "")
            or form.cleaned_data["remark"] != (rundown.remark or "")
        )
        if form.has_owner_id:
            owner_id = owner_obj.id if owner_obj is not None else None
            if owner_id != rundown.owner_id:
                content_changed = True
        if content_changed or new_status not in (
            Rundown.STATUS_FINALIZED, Rundown.STATUS_BROADCAST, Rundown.STATUS_ARCHIVED
        ):
            if is_ajax:
                return JsonResponse(
                    {
                        "ok": False,
                        "locked": True,
                        "msg": "节目单已定稿锁定，请先解锁后再编辑",
                        "version": rundown.version,
                    },
                    status=423,
                    json_dumps_params={"ensure_ascii": False},
                )
            return _edit_redirect(rd_id, request, "locked")
        values = {"status": new_status, "mod_time": now}
    else:
        values = {
            "title": form.cleaned_data["title"],
            "colname": colname,
            "default_column": (
                column_service.get_or_create_column(colname) if colname else None
            ),
            "remark": form.cleaned_data["remark"],
            "mod_time": now,
        }
        if form.has_status:
            values["status"] = new_status
        if form.has_owner_id:
            values["owner_id"] = owner_obj.id if owner_obj is not None else None
            values["owner_name"] = (
                owner_obj.username if owner_obj is not None else ""
            )[:20]
        # 旧表单/外部脚本不带 template_code 时不要清掉已绑定的方案。
        if form.has_template_code:
            values["template_code"] = form.cleaned_data["template_code"]
        old_status = int(rundown.status or 0)
        if (
            form.has_status
            and new_status != old_status
            and new_status in (
                Rundown.STATUS_FINALIZED, Rundown.STATUS_BROADCAST, Rundown.STATUS_ARCHIVED
            )
        ):
            values["locked"] = True
            values["unlocked_at"] = None
            values["unlocked_by_name"] = ""
            if new_status == Rundown.STATUS_FINALIZED or not rundown.finalized_at:
                values["finalized_at"] = now
                values["finalized_by_name"] = (request.user.username or "")[:20]
        elif form.has_status and new_status in (
            Rundown.STATUS_DRAFT, Rundown.STATUS_EDITING
        ):
            values["locked"] = False
            values["finalized_at"] = None
            values["finalized_by_name"] = ""
            values["unlocked_at"] = None
            values["unlocked_by_name"] = ""
    Rundown.objects.filter(pk=rd_id).update(**values)
    new_version = _bump_version(rd_id, now)
    # 状态推进到定稿/归档时自动冻结快照，供后续按快照打印/导出
    if (
        form.has_status
        and new_status in (Rundown.STATUS_FINALIZED, Rundown.STATUS_ARCHIVED)
        and new_status != int(rundown.status or 0)
    ):
        fresh = Rundown.objects.filter(pk=rd_id).first()
        if fresh is not None:
            kind = (
                RundownSnapshot.KIND_ARCHIVE
                if new_status == Rundown.STATUS_ARCHIVED
                else RundownSnapshot.KIND_FINAL
            )
            rd_snapshots.create_snapshot(
                fresh, kind=kind,
                actor_name=(request.user.username or "")[:20],
                note="状态推进自动保存",
            )
    if is_ajax:
        return JsonResponse(
            {
                "ok": True,
                "title": values.get("title", rundown.title or ""),
                "colname": values.get("colname", rundown.colname or ""),
                "remark": values.get("remark", rundown.remark or ""),
                "status": new_status,
                "locked": bool(
                    values.get("locked", rundown.locked)
                ),
                "version": new_version,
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
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    if rundown.locked:
        return _locked_redirect(rd_id, request)
    _save_posted_items(request, rd_id)
    now = datetime.now()
    bulk_ids = _parse_export_ids(request.POST.get("bulk_ids"))
    bulk_col_text = (request.POST.get("bulk_colname") or "").strip()
    if bulk_ids and bulk_col_text:
        target_col = "" if bulk_col_text == "__clear__" else bulk_col_text[:50]
        targets = list(RundownItem.objects.filter(rundown_id=rd_id, id__in=bulk_ids))
        for item in targets:
            column_service.set_item_columns(
                item, [target_col] if target_col else [], primary=target_col
            )
        RundownItem.objects.filter(
            rundown_id=rd_id, id__in=bulk_ids
        ).update(updated_at=now)
        _bump_version(rd_id, now)
        return _edit_redirect(rd_id, request, "appcol")
    colname = (
        (request.POST.get("md_colname") or request.POST.get("colname") or "").strip()[:50]
        or rundown.colname
    )
    if colname:
        column_service.apply_column_to_items(rundown, colname)
        column_service.set_rundown_default(rundown, colname)
        RundownItem.objects.filter(rundown_id=rd_id).update(updated_at=now)
        Rundown.objects.filter(pk=rd_id).update(mod_time=now)
        _bump_version(rd_id, now)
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
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    if rundown.locked:
        return _locked_redirect(rd_id, request)
    _save_posted_items(request, rd_id)
    form = RundownItemForm(request.POST)
    form.is_valid()
    data = form.cleaned_data
    colname = (data["colname"] or "").strip()[:50] or (rundown.colname or "").strip()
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
    column_service.set_item_columns(
        item, [colname] if colname else [], primary=colname
    )
    _bump_version(rd_id, now)
    return _edit_redirect(rd_id, request, focus=item.id)

@require_POST
@login_required
def rd_add_doc(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return JsonResponse({"ok": False, "msg": "节目单不存在"}, status=404)
    if _version_conflict(request, rundown):
        return JsonResponse(
            {
                "ok": False,
                "conflict": True,
                "msg": "节目单已被他人修改，请刷新页面后重试",
                "version": rundown.version,
            },
            status=409,
            json_dumps_params={"ensure_ascii": False},
        )
    if rundown.locked:
        return _locked_json(rundown)
    form = RundownAddDocForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"ok": False, "msg": form.first_error}, status=400)
    doc_id = form.cleaned_data["doc_id"]
    allow_dup = (request.POST.get("allow_dup") or "").strip() == "1"
    existing = RundownItem.objects.filter(rundown_id=rd_id, doc_id=doc_id).first()
    if existing and not allow_dup:
        return JsonResponse(
            {
                "ok": True,
                "dup": True,
                "version": rundown.version,
                "rundown": {
                    "id": rundown.id,
                    "rdate": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
                    "title": rundown.title or "未命名节目单",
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
    colname = (request.POST.get("colname") or "").strip()[:50] or (
        rundown.colname or ""
    ).strip()
    item = _doc_item_from_snapshot(
        rd_id, doc_id, snapshot, max_sort + 1, now, colname=colname
    )
    item.save()
    column_service.set_item_columns(
        item, [colname] if colname else [], primary=colname
    )
    new_version = _bump_version(rd_id, now)
    return JsonResponse(
        {
            "ok": True,
            "dup": False,
            "version": new_version,
            "rundown": {
                "id": rundown.id,
                "rdate": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
                "title": rundown.title or "未命名节目单",
                "colname": item.colname or rundown.colname or "",
                "sortno": item.sortno,
                "url": reverse("rd_edit", args=[rundown.id]),
            },
        },
        json_dumps_params={"ensure_ascii": False},
    )


@require_POST
@login_required
def rd_add_docs(request, rd_id: int):
    """批量加入稿件；已在单中的稿件默认跳过，allow_dup=1 时允许重复加入。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return JsonResponse({"ok": False, "msg": "节目单不存在"}, status=404)
    if _version_conflict(request, rundown):
        return JsonResponse(
            {
                "ok": False,
                "conflict": True,
                "msg": "节目单已被他人修改，请刷新页面后重试",
                "version": rundown.version,
            },
            status=409,
            json_dumps_params={"ensure_ascii": False},
        )
    if rundown.locked:
        return _locked_json(rundown)
    ids = _parse_export_ids(
        request.POST.get("doc_ids") or request.POST.get("ids") or ""
    )
    if not ids:
        return JsonResponse({"ok": False, "msg": "未选择稿件"}, status=400)
    allow_dup = (request.POST.get("allow_dup") or "").strip() == "1"
    colname = (request.POST.get("colname") or "").strip()[:50] or (
        rundown.colname or ""
    ).strip()
    prefix = rd_templates.title_prefix_for_rundown(rundown)
    existing = set(
        RundownItem.objects.filter(rundown_id=rd_id, doc_id__gt=0).values_list(
            "doc_id", flat=True
        )
    )
    from core import scope as doc_scope

    visible_ids = set(
        Doc.objects.filter(id__in=ids, deleted_at__isnull=True)
        .filter(doc_scope.filter_q(request.user))
        .values_list("id", flat=True)
    )
    pending: list[int] = []
    duplicated: list[int] = []
    missing = 0
    for doc_id in ids:
        if doc_id in existing and not allow_dup:
            duplicated.append(doc_id)
        elif doc_id not in visible_ids:
            missing += 1
        else:
            pending.append(doc_id)
    snapshots = _doc_snapshots(pending, prefix)
    max_sort = (
        RundownItem.objects.filter(rundown_id=rd_id).aggregate(value=Max("sortno"))["value"]
        or 0
    )
    now = datetime.now()
    new_items: list[RundownItem] = []
    added_ids: list[int] = []
    for doc_id in pending:
        snapshot = snapshots.get(doc_id)
        if snapshot is None:
            missing += 1
            continue
        max_sort += 1
        new_items.append(
            _doc_item_from_snapshot(
                rd_id, doc_id, snapshot, max_sort, now, colname=colname
            )
        )
        added_ids.append(doc_id)
    with transaction.atomic():
        if new_items:
            RundownItem.objects.bulk_create(new_items)
            for item in new_items:
                column_service.set_item_columns(
                    item, [colname] if colname else [], primary=colname
                )
        if new_items:
            new_version = _bump_version(rd_id, now)
        else:
            new_version = int(rundown.version or 0)
    return JsonResponse(
        {
            "ok": True,
            "added": len(new_items),
            "added_ids": added_ids,
            "duplicated": len(duplicated),
            "duplicated_ids": duplicated,
            "missing": missing,
            "version": new_version,
        },
        json_dumps_params={"ensure_ascii": False},
    )

@require_POST
@login_required
def rd_delete_item(request, rd_id: int, item_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    if rundown.locked:
        return _locked_redirect(rd_id, request)
    _save_posted_items(request, rd_id)
    RundownItem.objects.filter(pk=item_id, rundown_id=rd_id).delete()
    _bump_version(rd_id)
    return _edit_redirect(rd_id, request)

@require_POST
@login_required
def rd_move_item(request, rd_id: int, item_id: int, direction: str):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    if direction not in ("up", "down"):
        return _edit_redirect(rd_id, request)
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    if rundown.locked:
        return _locked_redirect(rd_id, request)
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
        _bump_version(rd_id)
    return _edit_redirect(rd_id, request, focus=item_id)


@require_POST
@login_required
def rd_sync_item(request, rd_id: int, item_id: int):
    """把单条稿件条目的标题/记者/来源同步为稿件当前值（保留人工改动）。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    if rundown.locked:
        return _locked_redirect(rd_id, request)
    item = RundownItem.objects.filter(pk=item_id, rundown_id=rd_id).first()
    if item is None:
        return _edit_redirect(rd_id, request)
    if item.item_type != 0 or not item.doc_id:
        return _edit_redirect(rd_id, request, "docmissing", focus=item.id)
    from core import scope as doc_scope

    visible = (
        Doc.objects.filter(pk=item.doc_id, deleted_at__isnull=True)
        .filter(doc_scope.filter_q(request.user)).exists()
    )
    live = _doc_live_map([item.doc_id]).get(item.doc_id) if visible else None
    if live is None or live["deleted"]:
        return _edit_redirect(rd_id, request, "docmissing", focus=item.id)
    changed = _sync_item_from_doc(
        item, live, force_title=(request.POST.get("force_title") or "") == "1"
    )
    if changed:
        item.save(
            update_fields=[
                "title", "reporter", "source",
                "doc_title_snapshot", "doc_reporter_snapshot",
                "doc_source_snapshot", "doc_ver_snapshot",
                "doc_status_snapshot", "updated_at",
            ]
        )
        _bump_version(rd_id)
    return _edit_redirect(
        rd_id, request, "synced" if changed else "syncsame", focus=item.id
    )


@require_POST
@login_required
def rd_sync_all(request, rd_id: int):
    """批量同步本单全部有变更的稿件条目（保留人工改动）。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    if rundown.locked:
        return _locked_redirect(rd_id, request)
    items = list(
        RundownItem.objects.filter(rundown_id=rd_id, item_type=0, doc_id__gt=0)
    )
    if not items:
        return _edit_redirect(rd_id, request, "syncsame")
    from core import scope as doc_scope

    doc_ids = [item.doc_id for item in items]
    visible_ids = set(
        Doc.objects.filter(id__in=doc_ids, deleted_at__isnull=True)
        .filter(doc_scope.filter_q(request.user))
        .values_list("id", flat=True)
    )
    live_map = _doc_live_map([doc_id for doc_id in doc_ids if doc_id in visible_ids])
    changed_items: list[RundownItem] = []
    for item in items:
        live = live_map.get(item.doc_id)
        if live is None or live["deleted"]:
            continue
        if _sync_item_from_doc(item, live):
            changed_items.append(item)
    if changed_items:
        with transaction.atomic():
            RundownItem.objects.bulk_update(
                changed_items,
                [
                    "title", "reporter", "source",
                    "doc_title_snapshot", "doc_reporter_snapshot",
                    "doc_source_snapshot", "doc_ver_snapshot",
                    "doc_status_snapshot", "updated_at",
                ],
            )
            _bump_version(rd_id)
    return _edit_redirect(
        rd_id, request, "syncedall" if changed_items else "syncsame"
    )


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
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    if rundown.locked:
        return _locked_redirect(rd_id, request)
    code = rd_templates.valid_profile_code(request.POST.get("template_code"))
    from core import output_bindings

    output_bindings.set_rundown_binding(
        rundown, code, actor_name=(request.user.username or "")[:20]
    )
    _bump_version(rd_id)
    return _edit_redirect(rd_id, request, "outset")


@require_POST
@login_required
def rd_unlock(request, rd_id: int):
    """解锁已定稿串联单的内容编辑，并写入系统日志留痕。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    now = datetime.now()
    username = (request.user.username or "")[:20]
    Rundown.objects.filter(pk=rd_id).update(
        locked=False, unlocked_at=now, unlocked_by_name=username, mod_time=now
    )
    _bump_version(rd_id, now)
    syslog.log_event(
        actor=request.user, category="resource",
        action="resource.rundown.unlock",
        summary="解锁节目单「%s」编辑" % (rundown.title or rd_id),
        target_type="rundown", target_id=rd_id,
        target_label=rundown.title or "",
        detail={"version": rundown.version, "unlocked_by": username},
    )
    return _edit_redirect(rd_id, request, "unlocked")


@require_POST
@login_required
def rd_lock(request, rd_id: int):
    """重新锁定串联单并冻结当前内容快照。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    now = datetime.now()
    username = (request.user.username or "")[:20]
    Rundown.objects.filter(pk=rd_id).update(
        locked=True, unlocked_at=None, unlocked_by_name="", mod_time=now
    )
    _bump_version(rd_id, now)
    fresh = Rundown.objects.filter(pk=rd_id).first()
    if fresh is not None:
        if int(fresh.status or 0) == Rundown.STATUS_ARCHIVED:
            kind = RundownSnapshot.KIND_ARCHIVE
        elif int(fresh.status or 0) in (Rundown.STATUS_FINALIZED, Rundown.STATUS_BROADCAST):
            kind = RundownSnapshot.KIND_FINAL
        else:
            kind = RundownSnapshot.KIND_MANUAL
        rd_snapshots.create_snapshot(
            fresh, kind=kind, actor_name=username, note="重新锁定自动保存"
        )
    syslog.log_event(
        actor=request.user, category="resource",
        action="resource.rundown.lock",
        summary="重新锁定节目单「%s」" % (rundown.title or rd_id),
        target_type="rundown", target_id=rd_id,
        target_label=rundown.title or "",
        detail={"version": rundown.version},
    )
    return _edit_redirect(rd_id, request, "relocked")


@require_POST
@login_required
def rd_snapshot_create(request, rd_id: int):
    """手动生成当前已保存内容的投影快照，供后续打印/导出复用。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    kind = (request.POST.get("kind") or RundownSnapshot.KIND_MANUAL).strip()
    if kind not in (RundownSnapshot.KIND_MANUAL, RundownSnapshot.KIND_PRINT):
        kind = RundownSnapshot.KIND_MANUAL
    snap = rd_snapshots.create_snapshot(
        rundown, kind=kind,
        actor_name=(request.user.username or "")[:20],
        note=(request.POST.get("note") or "手动保存当前版本")[:255],
    )
    syslog.log_event(
        actor=request.user, category="resource",
        action="resource.rundown.snapshot",
        summary="保存节目单「%s」历史版本 #%d" % (rundown.title or rd_id, snap.id),
        target_type="rundown", target_id=rd_id,
        target_label=rundown.title or "",
        detail={"snapshot_id": snap.id, "kind": kind, "version": snap.version},
    )
    return _edit_redirect(rd_id, request, "snapcreated")


@require_POST
@login_required
def rd_item_extra(request, rd_id: int):
    """保存单条条目的打印补充信息（来源/备注），不把它们挤进编单主表。"""
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    if rundown.locked:
        return _locked_redirect(rd_id, request)
    _save_posted_items(request, rd_id)
    item_id = to_int(request.POST.get("extra_item_id"), 0)
    item = RundownItem.objects.filter(pk=item_id, rundown_id=rd_id).first()
    if item is None:
        return _edit_redirect(rd_id, request)
    source = (request.POST.get("extra_source") or "").strip()[:100]
    remark = (request.POST.get("extra_remark") or "").strip()[:255]
    now = datetime.now()
    RundownItem.objects.filter(pk=item.id).update(
        source=source, remark=remark, updated_at=now
    )
    _bump_version(rd_id, now)
    return _edit_redirect(rd_id, request, "extra", focus=item.id)


def _save_locked_status(request, rundown: Rundown, rd_id: int):
    """锁定期间只允许把状态在定稿/已播/归档之间推进，内容字段必须保持原值。"""
    posted_status = request.POST.get("md_status")
    if posted_status is None:
        return _locked_redirect(rd_id, request)
    new_status = to_int(posted_status, -1)
    if new_status not in (
        Rundown.STATUS_FINALIZED, Rundown.STATUS_BROADCAST, Rundown.STATUS_ARCHIVED
    ):
        return _locked_redirect(rd_id, request)
    for post_key, attr in (
        ("md_title", "title"), ("md_colname", "colname"), ("md_remark", "remark"),
    ):
        if post_key in request.POST:
            if (request.POST.get(post_key) or "").strip() != (getattr(rundown, attr) or ""):
                return _locked_redirect(rd_id, request)
    if "md_owner_id" in request.POST:
        owner_id = to_int(request.POST.get("md_owner_id"), 0) or None
        if owner_id != rundown.owner_id:
            return _locked_redirect(rd_id, request)
    now = datetime.now()
    Rundown.objects.filter(pk=rd_id).update(status=new_status, mod_time=now)
    _bump_version(rd_id, now)
    if new_status == Rundown.STATUS_ARCHIVED and new_status != int(rundown.status or 0):
        fresh = Rundown.objects.filter(pk=rd_id).first()
        if fresh is not None:
            rd_snapshots.create_snapshot(
                fresh, kind=RundownSnapshot.KIND_ARCHIVE,
                actor_name=(request.user.username or "")[:20],
                note="状态推进自动保存",
            )
    return _edit_redirect(rd_id, request, "saved")


def _finalize_rundown(rd_id: int, request, status: int) -> None:
    """显式定稿：锁定内容、写入定稿信息并自动保存一份历史版本。"""
    now = datetime.now()
    username = (request.user.username or "")[:20]
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return
    values = {
        "status": status,
        "locked": True,
        "unlocked_at": None,
        "unlocked_by_name": "",
        "mod_time": now,
    }
    if status == Rundown.STATUS_FINALIZED or not rundown.finalized_at:
        values["finalized_at"] = now
        values["finalized_by_name"] = username
    Rundown.objects.filter(pk=rd_id).update(**values)
    _bump_version(rd_id, now)
    fresh = Rundown.objects.filter(pk=rd_id).first()
    if fresh is not None:
        kind = (
            RundownSnapshot.KIND_ARCHIVE
            if status == Rundown.STATUS_ARCHIVED
            else RundownSnapshot.KIND_FINAL
        )
        rd_snapshots.create_snapshot(
            fresh, kind=kind, actor_name=username,
            note="定稿并锁定" if status == Rundown.STATUS_FINALIZED else "状态推进自动保存",
        )
    syslog.log_event(
        actor=request.user, category="resource",
        action="resource.rundown.finalize",
        summary="定稿并锁定节目单「%s」" % (rundown.title or rd_id),
        target_type="rundown", target_id=rd_id,
        target_label=rundown.title or "",
        detail={"status": status, "version": rundown.version},
    )


@require_POST
@login_required
def rd_save_items(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("rd_list")
    if _version_conflict(request, rundown):
        return _edit_redirect(rd_id, request, "conflict")
    if rundown.locked:
        return _save_locked_status(request, rundown, rd_id)
    saved = _save_posted_items(request, rd_id)
    _save_meta_from_post(request, rd_id)
    raw_status = request.POST.get("md_status")
    posted_status = to_int(raw_status, -1) if raw_status is not None else -1
    finalize_status = None
    if posted_status in (
        Rundown.STATUS_FINALIZED, Rundown.STATUS_BROADCAST, Rundown.STATUS_ARCHIVED
    ):
        finalize_status = posted_status
    elif (request.POST.get("finalize") or "") == "1":
        finalize_status = Rundown.STATUS_FINALIZED
    if finalize_status is not None:
        _finalize_rundown(rd_id, request, finalize_status)
        return _edit_redirect(
            rd_id, request,
            "finalized" if finalize_status == Rundown.STATUS_FINALIZED else "saved",
        )
    if not saved and not request.POST.get("md_title"):
        return _edit_redirect(rd_id, request, "saved")
    _bump_version(rd_id)
    return _edit_redirect(rd_id, request, "saved")


@require_POST
@login_required
def rd_replay_item(request, rd_id: int, item_id: int):
    """把条目重播/再次选用到目标节目单：新建条目并写 replay_of 溯源。

    不改稿件分类栏目、不覆盖原条目；目标节目单已锁定或无权编辑时拒绝。
    """
    denied = _editor_area_guard(request)
    if denied:
        return denied
    source = RundownItem.objects.filter(pk=item_id, rundown_id=rd_id).first()
    if source is None:
        return JsonResponse({"ok": False, "msg": "来源条目不存在"}, status=404)
    target_id = to_int(request.POST.get("target_rd"), 0)
    target = Rundown.objects.filter(pk=target_id).first() if target_id else None
    if target is None:
        return JsonResponse({"ok": False, "msg": "目标节目单不存在"}, status=404)
    if target.locked:
        return JsonResponse({"ok": False, "msg": "目标节目单已定稿锁定"}, status=423)
    target_colname = (request.POST.get("colname") or "").strip()[:50] or (
        target.colname or ""
    ).strip()
    max_sort = (
        RundownItem.objects.filter(rundown_id=target.id)
        .aggregate(value=Max("sortno"))["value"] or 0
    )
    now = datetime.now()
    item = RundownItem.objects.create(
        rundown_id=target.id,
        sortno=max_sort + 1,
        item_type=source.item_type,
        doc_id=source.doc_id,
        colname=target_colname,
        replay_of_id=source.id,
        title=source.title,
        reporter=source.reporter,
        duration=source.duration,
        planned_duration_seconds=source.planned_duration_seconds,
        source=source.source,
        remark=source.remark,
        doc_title_snapshot=source.doc_title_snapshot,
        doc_reporter_snapshot=source.doc_reporter_snapshot,
        doc_source_snapshot=source.doc_source_snapshot,
        doc_ver_snapshot=source.doc_ver_snapshot,
        doc_status_snapshot=source.doc_status_snapshot,
        updated_at=now,
    )
    column_service.set_item_columns(
        item, [target_colname] if target_colname else [], primary=target_colname
    )
    _bump_version(target.id, now)
    return JsonResponse(
        {
            "ok": True,
            "item_id": item.id,
            "target_rd": target.id,
            "url": reverse("rd_edit", args=[target.id]),
        },
        json_dumps_params={"ensure_ascii": False},
    )
