"""播出串联单（v2）：列表 / 新建 / 编排 / 打印 / XLSX 导出。

旧站语义保留：条目分「系统稿件快照」与「自拟条目」；整单栏目可被条目继承；
时长统一入库 m:ss；条目顺序以 sortno 为准。旧实现中的「同 sortno 互换」
在重复序号时可能无效，这里改为「按稳定顺序整体重编号」，避免该遗留缺陷。
XLSX 使用 openpyxl 原生生成（不再走 HTML 伪装 .xls）。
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
from core.models import Doc, OAUser, Rundown, RundownCol, RundownItem, RundownTpl
from core.siteconfig import site_name
from core.tagconfig import platform_cfg

EDITOR_ROLES = {"bj", "admin"}
COL_LABELS = {
    "seq": "序号",
    "colname": "栏目",
    "title": "标题",
    "reporter": "记者/编辑",
    "duration": "时长",
    "source": "来源",
    "remark": "备注",
}
DEFAULT_COLS = "seq,colname,title,reporter,duration,source,remark"
EDIT_KEYS = ["colname", "title", "reporter", "duration", "source", "remark"]
DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
DUR_MMSS = re.compile(r"^([0-9]{1,3}):([0-9]{1,2})$")
DUR_MINSEC = re.compile(r"^([0-9]{1,3})分([0-9]{1,2})秒$")
DUR_MIN = re.compile(r"^([0-9]{1,3})分$")
DUR_SEC = re.compile(r"^([0-9]{1,4})秒$")
DUR_NUM = re.compile(r"^[0-9]{1,4}$")
SAFE_FILENAME = re.compile(r"[^\w\u4e00-\u9fff.-]+")
TOKEN_RE = re.compile(r"\{[a-z]+\}")
MAX_EXPORT = 50
DEFAULT_BLANK_ROWS = 8
DEFAULT_TXT_HEAD = "{sitename}{colname}（{date}），时长{duration}，节目单如下。"
DEFAULT_TXT_ITEM = "{seq}. {title}"
WORD_STYLE = (
    "@page{size:A4 {paper};margin:1.8cm;}"
    "body{font-family:SimSun,\"Microsoft YaHei\",serif;font-size:12pt;color:#000;}"
    "h1.rd-head{font-size:18pt;text-align:center;margin:0 0 8px;}"
    "p.rd-subline{margin:0 0 8px;font-size:11.5pt;}"
    "table.rd-table{border-collapse:collapse;width:100%;}"
    ".rd-table th,.rd-table td{border:1px solid #000;padding:5px 8px;height:1.9em;}"
    ".rd-table th{background:#eee;} .rd-c-title{text-align:left;}"
    ".rd-sign-name{font-weight:600;} .rd-sign-box{text-align:center;}"
    ".rd-sign{margin-top:14px;} .rd-sign-item{margin-right:28px;}"
)
WORD_STYLE_TEXT = (
    "@page{size:A4 {paper};margin:1.8cm;}"
    "body{font-family:SimSun,\"Microsoft YaHei\",serif;font-size:12pt;color:#000;}"
    "pre.rd-pre{font-family:inherit;font-size:12pt;white-space:pre-wrap;word-break:break-all;margin:0;}"
    "pre.rd-pgbrk{page-break-before:always;}"
)
WORD_NS = (
    '<html xmlns:o="urn:schemas-microsoft-com:office:office" '
    'xmlns:w="urn:schemas-microsoft-com:office:word" '
    'xmlns="http://www.w3.org/TR/REC-html40">'
)


def _is_editor(user) -> bool:
    return getattr(user, "role", "") in EDITOR_ROLES


def _editor_area_guard(request):
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")
    return None


def _to_int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _parse_date(raw: str | None) -> date | None:
    text = (raw or "").strip()
    match = DATE_RE.match(text)
    if not match:
        return None
    try:
        return date(*(int(x) for x in match.groups()))
    except ValueError:
        return None


def _shift_day(value: date, delta: int) -> date:
    return value + timedelta(days=delta)


def _register_col(name: str | None) -> None:
    value = (name or "").strip()[:50]
    if not value:
        return
    try:
        RundownCol.objects.get_or_create(name=value, defaults={"sortno": 0})
    except Exception:  # noqa: BLE001 —— 栏目字典登记失败不应阻断编排
        pass


def _duration_seconds(raw: str | None) -> int:
    """时长解析：空串视为 0；无法识别返回 -1。"""
    text = (raw or "").strip().replace("：", ":").replace(" ", "").replace("　", "")
    if not text:
        return 0
    match = DUR_MMSS.match(text)
    if match:
        minutes, seconds = int(match.group(1)), int(match.group(2))
        return minutes * 60 + seconds if seconds < 60 else -1
    match = DUR_MINSEC.match(text)
    if match:
        minutes, seconds = int(match.group(1)), int(match.group(2))
        return minutes * 60 + seconds if seconds < 60 else -1
    match = DUR_MIN.match(text)
    if match:
        return int(match.group(1)) * 60
    match = DUR_SEC.match(text)
    if match:
        return int(match.group(1))
    if DUR_NUM.match(text):
        if len(text) <= 2:
            return int(text)
        head, tail = text[:-2], text[-2:]
        if int(tail) < 60:
            return int(head) * 60 + int(tail)
        return int(text)
    return -1


def _duration_norm(raw: str | None) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    seconds = _duration_seconds(text)
    if seconds < 0:
        return text
    return f"{seconds // 60}:{seconds % 60:02d}"


def _duration_human(seconds: int) -> str:
    seconds = max(0, seconds)
    minutes = seconds // 60
    rest = seconds % 60
    if minutes >= 60:
        return f"{minutes // 60} 小时 {minutes % 60} 分"
    return f"{minutes} 分 {rest} 秒"


def _effective_cols(raw: str | None) -> list[str]:
    keys = [item.strip().lower() for item in (raw or "").split(",")]
    keys = [key for key in keys if key in COL_LABELS]
    return keys or DEFAULT_COLS.split(",")


def _template_payload(tpl: RundownTpl | None) -> dict:
    if tpl is None:
        return {
            "id": 0,
            "name": "默认模板",
            "scope": 0,
            "cols": _effective_cols(DEFAULT_COLS),
            "headtext": "{sitename} 播出串联单",
            "signline": "制作,审核",
            "signstyle": 0,
            "paper": 0,
            "defcol": "",
            "titleprefix": "{type}{col}",
            "headprefix": 0,
            "txthead": "",
            "txtitem": "",
        }
    return {
        "id": tpl.id,
        "name": tpl.name or "",
        "scope": _to_int(tpl.scope, 0),
        "cols": _effective_cols(tpl.cols),
        "headtext": tpl.headtext or "",
        "signline": tpl.signline or "",
        "signstyle": _to_int(tpl.signstyle, 0),
        "paper": 1 if _to_int(tpl.paper, 0) == 1 else 0,
        "defcol": tpl.defcol or "",
        "titleprefix": tpl.titleprefix or "",
        "headprefix": _to_int(tpl.headprefix, 0),
        "txthead": tpl.txthead or "",
        "txtitem": tpl.txtitem or "",
    }


def _template_for(tpl_id: int) -> dict:
    tpl = RundownTpl.objects.filter(pk=tpl_id).first() if tpl_id > 0 else None
    if tpl is None:
        tpl = RundownTpl.objects.order_by("id").first()
    return _template_payload(tpl)


def _prefix_text(pattern: str, platform: str, type_name: str, column_csv: str) -> str:
    text = pattern or ""
    if not text.strip():
        return ""
    text = text.replace("{platform}", f"【{platform}】" if platform else "")
    text = text.replace("{type}", f"【{type_name}】" if type_name else "")
    columns = "".join(f"【{item.strip()}】" for item in column_csv.split("、") if item.strip())
    return text.replace("{col}", columns)


def _doc_tag_parts(doc_id: int) -> tuple[str, str]:
    """返回 (类型标签名, 专栏标签名顿号串)。"""
    type_name = ""
    columns: list[str] = []
    for tag in tag_map([doc_id]).get(doc_id, []):
        kind = _to_int(tag.get("kind"), 3)
        name = tag.get("name") or ""
        if kind == 2 and not type_name:
            type_name = name
        elif kind != 1:
            columns.append(name)
    return type_name, "、".join(columns)


def _doc_snapshot(doc_id: int, tpl: dict) -> dict | None:
    doc = Doc.objects.filter(pk=doc_id).first()
    if doc is None:
        return None
    reporter = OAUser.objects.filter(pk=doc.Reporter).values_list("username", flat=True).first() or ""
    coops = list(collaborator_map([doc.id]).get(doc.id, {}).get("names", []))

    if reporter and coops:
        reporter_display = reporter + "、" + "、".join(coops)
    elif reporter:
        reporter_display = reporter
    else:
        reporter_display = "、".join(coops)

    doc_type = 1 if _to_int(doc.type, 0) == 1 else 0
    platforms = platform_cfg()
    type_tag, col_tags = _doc_tag_parts(doc.id)
    prefix = _prefix_text(tpl.get("titleprefix") or "", platforms[doc_type][0], type_tag, col_tags)
    title = prefix + (doc.DocTitle or "")
    return {
        "title": title,
        "reporter": reporter_display,
        "source": "新媒体" if doc_type == 1 else "标准",
        "type": doc_type,
    }


def _head_text(tpl: dict, rd: Rundown) -> str:
    text = tpl.get("headtext") or "{sitename} 播出串联单"
    site = site_name()
    title = rd.title or ""
    if tpl.get("headprefix") == 1:
        title = _prefix_text(tpl.get("titleprefix") or "", "", "", rd.colname or "") + title
    return (
        text.replace("{sitename}", site)
        .replace("{date}", rd.rdate.strftime("%Y-%m-%d") if rd.rdate else "")
        .replace("{title}", title)
    )


def _item_rows(rd: Rundown) -> list[dict]:
    items = list(RundownItem.objects.filter(rundown_id=rd.id).order_by("sortno", "id"))
    rows = []
    for item in items:
        rows.append(
            {
                "id": item.id,
                "sortno": item.sortno,
                "item_type": _to_int(item.item_type, 1),
                "doc_id": item.doc_id or 0,
                "colname": item.colname or "",
                "title": item.title or "",
                "reporter": item.reporter or "",
                "duration": item.duration or "",
                "source": item.source or "",
                "remark": item.remark or "",
            }
        )
    return rows


def _duration_sum(rows: list[dict]) -> tuple[int, int]:
    total = 0
    bad = 0
    for row in rows:
        seconds = _duration_seconds(row["duration"])
        if seconds < 0:
            bad += 1
        else:
            total += seconds
    return total, bad


def _col_suggestions() -> list[str]:
    names = list(RundownCol.objects.order_by("sortno", "id").values_list("name", flat=True)[:50])
    seen = set(names)
    for name in Rundown.objects.exclude(colname="").values_list("colname", flat=True).distinct()[:50]:
        text = (name or "").strip()
        if text and text not in seen:
            names.append(text)
            seen.add(text)
    return names


@role_required()
def rd_list(request):
    denied = _editor_area_guard(request)
    if denied:
        return denied

    today = date.today()
    target = _parse_date(request.GET.get("rd")) or today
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
            "scope": _to_int(t.scope, 0),
            "scope_label": {1: "标准稿件", 2: "新媒体"}.get(_to_int(t.scope, 0), "通用"),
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
    rdate = _parse_date(request.POST.get("rdate"))
    title = (request.POST.get("title") or "").strip()[:100]
    remark = (request.POST.get("remark") or "").strip()[:255]
    tpl_id = _to_int(request.POST.get("tpl_id"), 0)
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
            "scope": _to_int(t.scope, 0),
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
    tpl_id = _to_int(request.POST.get("tpl_id"), 0)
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
    doc_id = _to_int(request.POST.get("doc_id"), 0)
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
    if not _is_editor(request.user):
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
        item_id = _to_int(request.POST.get(f"i{index}"), 0)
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
        value = _to_int(chunk, 0)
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


@require_POST
@role_required()
def rd_delete(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("/rundown/")
    target = rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else ""
    with transaction.atomic():
        RundownItem.objects.filter(rundown_id=rd_id).delete()
        Rundown.objects.filter(pk=rd_id).delete()
    return redirect(f"/rundown/?rd={target}&msg=deleted")


@role_required()
def rd_pick(request):
    if not _is_editor(request.user):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    kw = (request.GET.get("kw") or "").strip()
    type_raw = (request.GET.get("type") or "").strip()
    status_raw = (request.GET.get("status") or "").strip()
    gjdate = _parse_date(request.GET.get("gj"))
    rd_id = _to_int(request.GET.get("rd"), 0)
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
                "type": 1 if _to_int(doc.type, 0) == 1 else 0,
                "status": _to_int(doc.status, 0),
                "date": doc.DocData.strftime("%Y-%m-%d") if doc.DocData else "",
                "added": doc.id in added,
            }
        )
    return JsonResponse({"ok": True, "items": items}, json_dumps_params={"ensure_ascii": False})


@role_required()
def rd_options(request):
    """按播出日期返回可选串联单，供稿件库批量“加入串联单”使用。"""
    if not _is_editor(request.user):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    target = _parse_date(request.GET.get("rd")) or date.today()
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
def rd_append_docs(request):
    """把稿件库勾选的稿件批量加入指定串联单（跳过已在本单的稿件）。"""
    if not _is_editor(request.user):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    rd_id = _to_int(request.POST.get("rd"), 0)
    ids = _parse_export_ids(request.POST.get("ids"))
    if rd_id <= 0:
        return JsonResponse({"ok": False, "msg": "未指定串联单"}, status=400)
    if not ids:
        return JsonResponse({"ok": False, "msg": "未选择稿件"}, status=400)
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return JsonResponse({"ok": False, "msg": "串联单不存在"}, status=404)

    tpl = _template_for(rundown.tpl_id)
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
            snapshot = _doc_snapshot(doc_id, tpl)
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


def _print_payload(rundown: Rundown, tpl: dict, blank_rows: int):
    rows = _item_rows(rundown)
    full_columns = rundown.colname or ""
    print_rows = []
    for seq, row in enumerate(rows, start=1):
        cells = []
        for key in tpl["cols"]:
            if key == "seq":
                cells.append(str(seq))
            elif key == "colname":
                cells.append(row["colname"] or full_columns)
            else:
                cells.append(row[key])
        print_rows.append({"theme": "", "cells": cells})
    blank_cells = []
    if blank_rows > 0:
        for i in range(blank_rows):
            cells = []
            for key in tpl["cols"]:
                cells.append(str(len(rows) + i + 1) if key == "seq" else "")
            blank_cells.append({"theme": "blank", "cells": cells})
    total_seconds, bad = _duration_sum(rows)
    return rows, print_rows, blank_cells, total_seconds, bad


def _fill_tokens(pattern: str, values: dict[str, str]) -> str:
    """一次性替换模板令牌：不把替换结果再交给后续令牌（避免内容被二次解析）。"""
    return TOKEN_RE.sub(lambda match: values.get(match.group(0), match.group(0)), pattern or "")


def _sign_lines(tpl: dict) -> list[str]:
    return [item.strip() for item in (tpl.get("signline") or "").split(",") if item.strip()]


def _export_table_html(tpl: dict, rows: list[dict], full_col: str, blank_rows: int) -> str:
    columns = tpl["cols"]
    head_cells = "".join(f"<th>{escape(COL_LABELS[key])}</th>" for key in columns)
    body_cells = []
    for seq, row in enumerate(rows, start=1):
        cells = []
        for key in columns:
            if key == "seq":
                cells.append(f'<td class="rd-c-seq">{seq}</td>')
                continue
            value = (row["colname"] or full_col) if key == "colname" else row[key]
            cls = ' class="rd-c-title"' if key == "title" else ""
            cells.append(f"<td{cls}>{escape(value or '')}</td>")
        body_cells.append(f'<tr class="rd-it-tr">{"".join(cells)}</tr>')

    for offset in range(blank_rows):
        cells = []
        for key in columns:
            if key == "seq":
                cells.append(f'<td class="rd-c-seq">{len(rows) + offset + 1}</td>')
            else:
                cells.append("<td>&nbsp;</td>")
        body_cells.append(f"<tr>{''.join(cells)}</tr>")

    if not rows and blank_rows == 0:
        body_cells.append(
            f'<tr><td colspan="{len(columns)}" class="rd-empty">本单暂无条目</td></tr>'
        )

    sign_lines = _sign_lines(tpl)
    inline_sign = _to_int(tpl.get("signstyle"), 0) == 1
    if inline_sign and sign_lines:
        if len(columns) >= 3:
            name_span = len(columns) - 2
            for name in sign_lines:
                body_cells.append(
                    f'<tr class="rd-sign-tr"><td colspan="{name_span}" class="rd-sign-name">'
                    f'{escape(name)}</td><td class="rd-sign-box">签字</td>'
                    f'<td class="rd-sign-box">日期</td></tr>'
                )
        elif columns:
            for name in sign_lines:
                body_cells.append(
                    f'<tr class="rd-sign-tr"><td colspan="{len(columns)}" class="rd-sign-name">'
                    f'{escape(name)}　签字：＿＿＿＿＿　日期：＿＿＿＿＿</td></tr>'
                )

    html = (
        f'<table class="rd-table"><thead><tr>{head_cells}</tr></thead>'
        f'<tbody>{"".join(body_cells)}</tbody></table>'
    )
    if sign_lines and not inline_sign:
        html += (
            '<div class="rd-sign">'
            + "".join(
                f'<span class="rd-sign-item">{escape(name)}：'
                f'<span class="rd-sign-line"></span></span>'
                for name in sign_lines
            )
            + "</div>"
        )
    return html


def _export_body_html(tpl: dict, rd: Rundown, rows: list[dict], blank_rows: int) -> str:
    subline = "播出日期：" + (rd.rdate.strftime("%Y-%m-%d") if rd.rdate else "")
    if "duration" in tpl["cols"]:
        total_seconds, bad = _duration_sum(rows)
        subline += "　总时长：" + _duration_human(total_seconds)
        if bad:
            subline += f"（另有 {bad} 条时长待核）"
    return (
        f'<h1 class="rd-head">{escape(_head_text(tpl, rd))}</h1>'
        f'<p class="rd-subline">{escape(subline)}</p>'
        + _export_table_html(tpl, rows, rd.colname or "", blank_rows)
    )


def _word_doc_html(title: str, body: str, paper: int, text_mode: bool = False) -> str:
    style = (WORD_STYLE_TEXT if text_mode else WORD_STYLE).replace(
        "{paper}", "portrait" if paper == 1 else "landscape"
    )
    return (
        WORD_NS
        + '<head><meta charset="utf-8"><title>' + escape(title) + "</title>"
        + "<!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View>"
        + "</w:WordDocument></xml><![endif]-->"
        + "<style>" + style + "</style></head><body>" + body + "</body></html>"
    )


def _text_export(tpl: dict, rd: Rundown, rows: list[dict]) -> str:
    """模板 txthead/txtitem 令牌合成纯文本；空令牌模式采用内置默认。"""
    head_pattern = (tpl.get("txthead") or "").strip() or DEFAULT_TXT_HEAD
    item_pattern = (tpl.get("txtitem") or "").strip() or DEFAULT_TXT_ITEM
    total_seconds, bad = _duration_sum(rows)
    duration = _duration_human(total_seconds)
    if bad:
        duration += f"（另有 {bad} 条待核）"
    full_col = rd.colname or ""
    head = _fill_tokens(
        head_pattern,
        {
            "{sitename}": site_name(),
            "{colname}": full_col,
            "{date}": rd.rdate.strftime("%Y-%m-%d") if rd.rdate else "",
            "{duration}": duration,
            "{title}": rd.title or "",
        },
    )
    lines = []
    for seq, row in enumerate(rows, start=1):
        lines.append(
            _fill_tokens(
                item_pattern,
                {
                    "{seq}": str(seq),
                    "{title}": row["title"] or "",
                    "{colname}": row["colname"] or full_col,
                    "{dur}": row["duration"] or "",
                    "{remark}": row["remark"] or "",
                },
            )
        )
    return head + "".join("\r\n" + line for line in lines)


def _export_entry_name(rd: Rundown, ext: str) -> str:
    base = (
        f"{rd.rdate.strftime('%Y-%m-%d')}_{rd.title or ''}"
        if rd.rdate
        else (rd.title or "串联单")
    )
    safe = SAFE_FILENAME.sub("_", base).strip("_") or "串联单"
    return f"{safe}({rd.id}).{ext}"


def _attachment_response(data: bytes, filename: str, content_type: str) -> HttpResponse:
    suffix = Path(filename).suffix or ".dat"
    response = HttpResponse(data, content_type=content_type)
    response["Content-Disposition"] = (
        f'attachment; filename="export{suffix}"; filename*=UTF-8\'\'{quote(filename)}'
    )
    return response


def _export_error(message: str) -> JsonResponse:
    return JsonResponse(
        {"ok": False, "msg": message},
        status=400,
        json_dumps_params={"ensure_ascii": False},
    )


def _parse_export_ids(raw: str | None) -> list[int]:
    seen: set[int] = set()
    for chunk in (raw or "").split(","):
        text = chunk.strip()
        if not text or len(text) > 9 or not text.isdigit():
            continue
        value = int(text)
        if value > 0:
            seen.add(value)
    return sorted(seen)


@role_required()
def rd_export(request):
    """串联单批量导出：勾选（ids）或日期段（from/to/col/tpl）→ ZIP / 合并文件。

    旧站先返回 JSON 再由前端打包；v2 直接由服务端生成 ZIP 与合并文档，
    不再依赖浏览器端 zip 工具。输出上限与旧站一致（50 份）。
    """
    denied = _editor_area_guard(request)
    if denied:
        return denied

    fmt = "txt" if (request.GET.get("fmt") or "").strip().lower() == "txt" else "doc"
    shape = (request.GET.get("shape") or "zip").strip().lower()
    if shape not in ("zip", "merge", "word"):
        shape = "zip"
    if shape == "word" and fmt != "txt":
        shape = "merge"
    blank_rows = min(max(_to_int(request.GET.get("blank"), DEFAULT_BLANK_ROWS), 0), 20)
    tpl_override = _to_int(request.GET.get("tpl"), 0)

    from_raw = (request.GET.get("from") or "").strip()
    to_raw = (request.GET.get("to") or "").strip()
    range_mode = bool(from_raw or to_raw)
    if range_mode:
        start = _parse_date(from_raw) or _parse_date(to_raw)
        end = _parse_date(to_raw) or start
        if start is None or end is None:
            return _export_error("日期段无效")
        queryset = Rundown.objects.filter(rdate__range=(start, end))
        col_filter = (request.GET.get("col") or "").strip()
        if col_filter:
            queryset = queryset.filter(colname=col_filter)
        if tpl_override > 0:
            queryset = queryset.filter(tpl_id=tpl_override)
        ids = list(
            queryset.order_by("rdate", "id").values_list("id", flat=True)[: MAX_EXPORT + 1]
        )
        if not ids:
            return _export_error("该日期段（含栏目、模板筛选）没有串联单")
        if len(ids) > MAX_EXPORT:
            return _export_error(f"该日期段超过 {MAX_EXPORT} 份，请缩小日期范围或指定栏目")
    else:
        ids = _parse_export_ids(request.GET.get("ids"))
        if not ids:
            return _export_error("未选择串联单")
        if len(ids) > MAX_EXPORT:
            return _export_error(f"一次最多导出 {MAX_EXPORT} 份串联单")

    found = {rundown.id: rundown for rundown in Rundown.objects.filter(pk__in=ids)}
    ordered = [found[rd_id] for rd_id in ids if rd_id in found]
    if not ordered:
        return _export_error("没有符合条件的串联单")

    template_cache: dict[int, dict] = {}

    def resolve_template(rundown: Rundown) -> dict:
        tpl_id = tpl_override or _to_int(rundown.tpl_id, 0)
        if tpl_id not in template_cache:
            template_cache[tpl_id] = _template_for(tpl_id)
        return template_cache[tpl_id]

    entries = []
    for rundown in ordered:
        tpl = resolve_template(rundown)
        rows = _item_rows(rundown)
        if fmt == "txt":
            entries.append(
                {
                    "id": rundown.id,
                    "paper": tpl["paper"],
                    "text": _text_export(tpl, rundown, rows),
                    "body": "",
                    "html": "",
                }
            )
        else:
            body = _export_body_html(tpl, rundown, rows, blank_rows)
            entries.append(
                {
                    "id": rundown.id,
                    "paper": tpl["paper"],
                    "text": "",
                    "body": body,
                    "html": _word_doc_html(_head_text(tpl, rundown), body, tpl["paper"]),
                }
            )

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    count = len(entries)
    prefix = "串联单纯文本" if fmt == "txt" else "串联单导出"

    if shape == "zip":
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            for entry in entries:
                ext = "txt" if fmt == "txt" else "doc"
                content = entry["text"] if fmt == "txt" else entry["html"]
                archive.writestr(
                    _export_entry_name(found[entry["id"]], ext),
                    ("\ufeff" + content).encode("utf-8"),
                )
        return _attachment_response(
            stream.getvalue(),
            f"{prefix}_{stamp}_{count}份.zip",
            "application/zip",
        )

    if fmt == "txt" and shape == "word":
        body = "".join(
            f'<pre class="rd-pre{" rd-pgbrk" if index else ""}">{escape(entry["text"])}</pre>'
            for index, entry in enumerate(entries)
        )
        html = _word_doc_html("串联单纯文本合并导出", body, entries[0]["paper"], text_mode=True)
        return _attachment_response(
            ("\ufeff" + html).encode("utf-8"),
            f"串联单纯文本合并_{stamp}_{count}份.doc",
            "application/msword",
        )

    if fmt == "txt":
        merged = "\ufeff" + "\r\n\r\n".join(entry["text"] for entry in entries)
        return _attachment_response(
            merged.encode("utf-8"),
            f"串联单纯文本_{stamp}_{count}份.txt",
            "text/plain",
        )

    body = '<div style="page-break-before:always"></div>'.join(
        entry["body"] for entry in entries
    )
    html = _word_doc_html("串联单合并导出", body, entries[0]["paper"])
    return _attachment_response(
        ("\ufeff" + html).encode("utf-8"),
        f"串联单合并_{stamp}_{count}份.doc",
        "application/msword",
    )



@role_required()
def rd_print(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("/rundown/")
    tpl_req = _to_int(request.GET.get("tpl"), 0)
    tpl = _template_for(tpl_req or rundown.tpl_id)
    blank_rows = _to_int(request.GET.get("blank"), 8)
    blank_rows = min(max(blank_rows, 0), 20)
    rows, print_rows, blank_cells, total_seconds, bad = _print_payload(rundown, tpl, blank_rows)
    head_line = _head_text(tpl, rundown)
    templates = [
        {"id": t.id, "name": t.name or ""}
        for t in RundownTpl.objects.order_by("id")
    ]
    return render(
        request,
        "rundown/print.html",
        {
            "rd": rundown,
            "rd_date": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
            "tpl": tpl,
            "templates": templates,
            "col_labels": COL_LABELS,
            "print_cols": [COL_LABELS[key] for key in tpl["cols"]],
            "print_rows": print_rows,
            "blank_rows": blank_cells,
            "head_line": head_line,
            "show_duration": "duration" in tpl["cols"],
            "total_duration": _duration_human(total_seconds),
            "bad_duration": bad,
            "paper": tpl["paper"],
            "sign_lines": _sign_lines(tpl),
            "signstyle": tpl["signstyle"],
            "sign_inline": tpl["signstyle"] == 1,
            "sign_name_span": max(0, len(tpl["cols"]) - 2),
            "ed_data": {
                "rd": rundown.id,
                "cols": tpl["cols"],
                "ids": [row["id"] for row in rows],
            },
        },
    )


def _xlsx_template_path() -> Path:
    return Path(settings.MEDIA_ROOT) / "rundown_template.xlsx"


def _item_token_values(item: dict, seq: int, full_col: str) -> dict[str, str]:
    return {
        "{i_seq}": str(seq),
        "{i_colname}": item["colname"] or full_col,
        "{i_title}": item["title"],
        "{i_reporter}": item["reporter"],
        "{i_duration}": item["duration"],
        "{i_source}": item["source"],
        "{i_remark}": item["remark"],
    }


def _fill_xlsx_template(rundown: Rundown, tpl: dict) -> bytes:
    """按 {i_*} 条目块克隆填充上传的 XLSX 模板，保留样式/行高/合并单元格。"""
    from openpyxl import load_workbook

    rows = _item_rows(rundown)
    total_seconds, _bad = _duration_sum(rows)
    full_col = rundown.colname or ""
    header_values = {
        "{sitename}": site_name(),
        "{date}": rundown.rdate.strftime("%Y-%m-%d") if rundown.rdate else "",
        "{title}": rundown.title or "",
        "{col}": full_col,
        "{totdur}": _duration_human(total_seconds) if "duration" in tpl["cols"] else "",
    }
    item_values = [_item_token_values(row, index + 1, full_col) for index, row in enumerate(rows)]
    if not item_values:
        item_values = [_item_token_values(
            {"colname": "", "title": "", "reporter": "", "duration": "", "source": "", "remark": ""},
            1,
            full_col,
        )]

    workbook = load_workbook(_xlsx_template_path())
    for sheet in workbook.worksheets:
        max_row = sheet.max_row
        max_col = sheet.max_column
        block_rows = []
        for row_index in range(1, max_row + 1):
            if any(
                isinstance(sheet.cell(row=row_index, column=col_index).value, str)
                and "{i_" in sheet.cell(row=row_index, column=col_index).value
                for col_index in range(1, max_col + 1)
            ):
                block_rows.append(row_index)
        block_start = min(block_rows) if block_rows else 0
        block_end = max(block_rows) if block_rows else 0
        block_h = block_end - block_start + 1 if block_rows else 0
        item_count = len(item_values)

        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    for key, replacement in header_values.items():
                        cell.value = cell.value.replace(key, replacement)

        if not block_rows:
            continue

        style_rows = []
        for offset in range(block_h):
            source_row = block_start + offset
            cells = {}
            for col_index in range(1, max_col + 1):
                source = sheet.cell(row=source_row, column=col_index)
                cells[col_index] = {
                    "value": source.value,
                    "style": {
                        "font": copy(source.font) if source.has_style else None,
                        "fill": copy(source.fill) if source.has_style else None,
                        "border": copy(source.border) if source.has_style else None,
                        "alignment": copy(source.alignment) if source.has_style else None,
                        "protection": copy(source.protection) if source.has_style else None,
                        "number_format": source.number_format,
                    }
                }
            style_rows.append({"height": sheet.row_dimensions[source_row].height, "cells": cells})
        block_merges = [
            m for m in sheet.merged_cells.ranges
            if m.min_row >= block_start and m.max_row <= block_end
        ]
        below_merges = [m for m in sheet.merged_cells.ranges if m.min_row > block_end]
        below_heights = {
            row_index: sheet.row_dimensions[row_index].height
            for row_index in range(block_end + 1, max_row + 1)
            if sheet.row_dimensions[row_index].height is not None
        }

        delta = item_count * block_h - block_h
        if delta > 0:
            sheet.insert_rows(block_end + 1, delta)
            for row_index, height in below_heights.items():
                sheet.row_dimensions[row_index + delta].height = height
            current = {str(m): m for m in sheet.merged_cells.ranges}
            for merged in below_merges:
                shifted = (
                    merged.min_col, merged.min_row + delta,
                    merged.max_col, merged.max_row + delta,
                )
                shifted_str = f"{sheet.cell(row=shifted[1], column=shifted[0]).coordinate}:{sheet.cell(row=shifted[3], column=shifted[2]).coordinate}"
                if shifted_str not in current:
                    try:
                        sheet.merged_cells.ranges.remove(merged)
                    except (KeyError, ValueError):
                        pass
                    sheet.merge_cells(
                        start_row=merged.min_row + delta, start_column=merged.min_col,
                        end_row=merged.max_row + delta, end_column=merged.max_col,
                    )

        for item_index in range(item_count):
            values = item_values[item_index]
            for offset in range(block_h):
                target_row = block_start + item_index * block_h + offset
                if item_index > 0:
                    if style_rows[offset]["height"] is not None:
                        sheet.row_dimensions[target_row].height = style_rows[offset]["height"]
                    for col_index, info in style_rows[offset]["cells"].items():
                        style = info["style"]
                        target = sheet.cell(row=target_row, column=col_index)
                        target.value = info["value"]
                        if style["font"] is not None:
                            target.font = copy(style["font"])
                            target.fill = copy(style["fill"])
                            target.border = copy(style["border"])
                            target.alignment = copy(style["alignment"])
                            target.protection = copy(style["protection"])
                        target.number_format = style["number_format"]
                    for merged in block_merges:
                        sheet.merge_cells(
                            start_row=merged.min_row + item_index * block_h,
                            start_column=merged.min_col,
                            end_row=merged.max_row + item_index * block_h,
                            end_column=merged.max_col,
                        )
                for col_index in range(1, max_col + 1):
                    cell = sheet.cell(row=target_row, column=col_index)
                    if isinstance(cell.value, str) and "{i_" in cell.value:
                        text = cell.value
                        for key, replacement in values.items():
                            text = text.replace(key, replacement)
                        cell.value = text

    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def _xlsx_download(rundown: Rundown, data: bytes) -> HttpResponse:
    filename = f"串联单_{rundown.rdate.strftime('%Y-%m-%d') if rundown.rdate else ''}_{rundown.title or ''}.xlsx"
    filename = SAFE_FILENAME.sub("_", filename).strip("_") or "串联单.xlsx"
    response = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = (
        f"attachment; filename=\"rundown.xlsx\"; filename*=UTF-8''{quote(filename)}"
    )
    return response


def _xlsx_response(rundown: Rundown, tpl: dict) -> HttpResponse:
    if _xlsx_template_path().exists():
        try:
            return _xlsx_download(rundown, _fill_xlsx_template(rundown, tpl))
        except Exception:  # noqa: BLE001 —— 模板损坏时回退内置版式
            pass
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    rows = _item_rows(rundown)
    total_seconds, _bad = _duration_sum(rows)
    columns = tpl["cols"]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "串联单"
    ncols = max(1, len(columns))
    last_col = get_column_letter(ncols)

    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    sheet.merge_cells(f"A1:{last_col}1")
    sheet["A1"] = _head_text(tpl, rundown)
    sheet["A1"].font = Font(name="宋体", size=15, bold=True)
    sheet["A1"].alignment = center
    sheet["A1"].border = border

    subline = f"播出日期：{rundown.rdate.strftime('%Y-%m-%d') if rundown.rdate else ''}"
    if "duration" in columns:
        subline += f"　总时长：{_duration_human(total_seconds)}"
    sheet.merge_cells(f"A2:{last_col}2")
    sheet["A2"] = subline
    sheet["A2"].font = Font(name="宋体", size=11)
    sheet["A2"].alignment = left
    sheet["A2"].border = border

    header_row = 3
    header_fill = PatternFill("solid", fgColor="EEEEEE")
    for index, key in enumerate(columns, start=1):
        cell = sheet.cell(row=header_row, column=index, value=COL_LABELS[key])
        cell.font = Font(name="宋体", size=11, bold=True)
        cell.alignment = center
        cell.border = border
        cell.fill = header_fill

    widths = {"seq": 6, "colname": 16, "title": 42, "reporter": 18, "duration": 10, "source": 12, "remark": 24}
    for index, key in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = widths.get(key, 14)

    full_col = rundown.colname or ""
    for row_index, row in enumerate(rows, start=header_row + 1):
        for col_index, key in enumerate(columns, start=1):
            if key == "seq":
                value = row_index - header_row
            elif key == "colname":
                value = row["colname"] or full_col
            else:
                value = row[key]
            cell = sheet.cell(row=row_index, column=col_index, value=value)
            cell.font = Font(name="宋体", size=11)
            cell.border = border
            cell.alignment = center if key in ("seq", "duration") else left

    if tpl["signline"]:
        sign_row = header_row + len(rows) + 1
        sheet.merge_cells(start_row=sign_row, start_column=1, end_row=sign_row, end_column=ncols)
        sheet.cell(row=sign_row, column=1, value="　　".join(f"{s}：________" for s in tpl["signline"].split(",") if s.strip()))
        sheet.cell(row=sign_row, column=1).border = border
        sheet.cell(row=sign_row, column=1).alignment = left

    sheet.freeze_panes = f"A{header_row + 1}"
    sheet.print_title_rows = f"{header_row}:{header_row}"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.orientation = "portrait" if tpl["paper"] == 1 else "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_margins.left = 0.4
    sheet.page_margins.right = 0.4
    sheet.page_margins.top = 0.5
    sheet.page_margins.bottom = 0.5

    stream = io.BytesIO()
    workbook.save(stream)
    data = stream.getvalue()

    return _xlsx_download(rundown, data)


@role_required()
def rd_xlsx(request, rd_id: int):
    denied = _editor_area_guard(request)
    if denied:
        return denied
    rundown = Rundown.objects.filter(pk=rd_id).first()
    if rundown is None:
        return redirect("/rundown/")
    tpl = _template_for(_to_int(request.GET.get("tpl"), 0) or rundown.tpl_id)
    return _xlsx_response(rundown, tpl)
