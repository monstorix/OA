"""审播单（v2）：稿件多选、A5 对切打印视图、HTML 下载与 openpyxl XLSX 导出。

版式语义沿用旧站：每张 A4 放两篇（横向左右、纵向上下），虚线为切割参考；
行定义来自 docform_tpl.rowdef（`标签|取值键`，同行多组用 `;` 分隔）。
旧站打印页的“就地快速编辑”暂未移植，本轮先保证生成/打印/导出链路。
"""

from __future__ import annotations

import html
import io
import re
from datetime import datetime
from urllib.parse import quote

from django.db import connection
from django.http import HttpResponse
from django.shortcuts import redirect, render

from core.decorators import role_required
from core.models import Doc, DocformTpl, OAUser
from core.siteconfig import site_name
from core.tagconfig import platform_cfg

EDITOR_ROLES = {"bj", "admin"}
FORM_KEYS = {"title", "reporter", "gjdata", "doctype", "tags", "status", "docid", "content", "blank"}
DEFAULT_ROWDEF = (
    "稿件标题|title\n"
    "来源（记者）|reporter;播出时间|gjdata\n"
    "初审人|blank\n"
    "复审人|blank\n"
    "终审人|blank\n"
    "播音|blank;备注|blank"
)
TAG_RE = re.compile(r"<[^>]+>")
SAFE_FILENAME = re.compile(r"[^\w\u4e00-\u9fff.-]+")


def _is_editor(user) -> bool:
    return getattr(user, "role", "") in EDITOR_ROLES


def _editor_guard(request):
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")
    return None


def _template_payload(tpl: DocformTpl | None) -> dict:
    if tpl is None:
        return {
            "id": 0,
            "name": "审播单（默认）",
            "headtext": "{sitename} 审播单",
            "rowdef": DEFAULT_ROWDEF,
            "paper": 0,
            "headprefix": 0,
            "titleprefix": "{type}{col}",
            "remark": "",
        }
    return {
        "id": tpl.id,
        "name": tpl.name or "",
        "headtext": tpl.headtext or "",
        "rowdef": tpl.rowdef or DEFAULT_ROWDEF,
        "paper": 1 if (tpl.paper or 0) == 1 else 0,
        "headprefix": 1 if (tpl.headprefix or 0) == 1 else 0,
        "titleprefix": tpl.titleprefix or "{type}{col}",
        "remark": tpl.remark or "",
    }


def _template_for(tpl_id: int) -> dict:
    tpl = DocformTpl.objects.filter(pk=tpl_id).first() if tpl_id > 0 else None
    if tpl is None:
        tpl = DocformTpl.objects.order_by("id").first()
    return _template_payload(tpl)


def _to_int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _parse_ids(values: list[str]) -> list[int]:
    result: list[int] = []
    for raw in values:
        for chunk in (raw or "").split(","):
            value = _to_int(chunk, 0)
            if 0 < value <= 999999999 and value not in result:
                result.append(value)
    return result


def _prefix_text(pattern: str, platform: str, type_name: str, column_csv: str) -> str:
    text = pattern or ""
    if not text.strip():
        return ""
    text = text.replace("{platform}", f"【{platform}】" if platform else "")
    text = text.replace("{type}", f"【{type_name}】" if type_name else "")
    columns = "".join(f"【{item.strip()}】" for item in column_csv.split("、") if item.strip())
    return text.replace("{col}", columns)


def _doc_tags(doc_id: int) -> tuple[str, list[str]]:
    type_name = ""
    columns: list[str] = []
    with connection.cursor() as cur:
        cur.execute(
            "SELECT t.name, t.kind FROM doc_tags dt INNER JOIN tags t ON t.id = dt.tags_id "
            "WHERE dt.doc_id=%s ORDER BY t.kind, t.id",
            [doc_id],
        )
        for name, kind in cur.fetchall():
            kind = _to_int(kind, 3)
            if kind == 2 and not type_name:
                type_name = name or ""
            elif kind != 1:
                columns.append(name or "")
    return type_name, columns


def _doc_values(
    doc: Doc,
    tpl: dict,
    platform_names: dict[int, str],
) -> dict[str, str]:
    main_id = doc.Reporter or 0
    main_name = OAUser.objects.filter(pk=main_id).values_list("username", flat=True).first() or ""
    cos: list[str] = []
    if doc.Reporter:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT u.username FROM doc_reporters dr INNER JOIN oauser u ON u.id = dr.user_id "
                "WHERE dr.doc_id=%s AND dr.user_id <> %s ORDER BY dr.user_id",
                [doc.id, doc.Reporter],
            )
            cos = [row[0] or "" for row in cur.fetchall() if row[0]]
    else:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT u.username FROM doc_reporters dr INNER JOIN oauser u ON u.id = dr.user_id "
                "WHERE dr.doc_id=%s ORDER BY dr.user_id",
                [doc.id],
            )
            cos = [row[0] or "" for row in cur.fetchall() if row[0]]

    reporter = "、".join([name for name in [main_name, *cos] if name])
    doc_type = 1 if _to_int(doc.type, 0) == 1 else 0
    type_tag, col_tags = _doc_tags(doc.id)
    prefix = _prefix_text(tpl["titleprefix"], platform_names[doc_type], type_tag, "、".join(col_tags))
    title_show = prefix + (doc.DocTitle or "")
    tag_values = [name for name in [type_tag, *col_tags] if name]
    status = _to_int(doc.status, 0)
    status_text = {1: "已通过", 2: "未通过"}.get(status, "未审")
    return {
        "title": title_show,
        "title_raw": doc.DocTitle or "",
        "reporter": reporter,
        "gjdata": doc.gjdata.strftime("%Y-%m-%d") if doc.gjdata else "",
        "doctype": "新媒体稿件" if doc_type == 1 else "标准稿件",
        "tags": "、".join(tag_values),
        "status": status_text,
        "docid": f"#{doc.id}",
        "content": doc.DocContent or "",
    }


def _head_line(tpl: dict, values: dict[str, str]) -> str:
    text = tpl["headtext"] or "{sitename} 审播单"
    title = values["title"] if tpl["headprefix"] == 1 else values["title_raw"]
    return (
        text.replace("{sitename}", site_name())
        .replace("{date}", values["gjdata"])
        .replace("{title}", title)
    )


def _row_height(key: str, pair_count: int) -> int:
    if key == "title":
        return 200
    if key == "blank":
        return 56 if pair_count == 1 else 52
    if key == "content":
        return 96
    return 40


def _build_doc_payload(doc: Doc, tpl: dict, platforms: dict[int, tuple[str, str]]) -> dict:
    values = _doc_values(doc, tpl, {k: v[0] for k, v in platforms.items()})
    parsed_lines = []
    max_pairs = 1
    for raw_line in tpl["rowdef"].splitlines():
        line = raw_line.strip()
        if not line:
            continue
        pairs = []
        for raw_pair in line.split(";"):
            part = raw_pair.strip()
            if not part:
                continue
            if "|" in part:
                label, key = part.split("|", 1)
                key = key.strip().lower()
                if key not in FORM_KEYS:
                    key = ""
            else:
                label, key = part, ""
            pairs.append({"label": label.strip(), "key": key})
        if pairs:
            parsed_lines.append(pairs)
            max_pairs = max(max_pairs, len(pairs))

    rows = []
    for pairs in parsed_lines:
        cells = []
        for index, pair in enumerate(pairs):
            key = pair["key"]
            value = values.get(key, "")
            colspan = 1
            if index == len(pairs) - 1 and len(pairs) < max_pairs:
                colspan = (max_pairs - len(pairs)) * 2 + 1
            cells.append(
                {
                    "label": pair["label"],
                    "value": value if key != "blank" else "",
                    "html": key == "content",
                    "colspan": colspan,
                }
            )
        rows.append({"height": max(_row_height(pair["key"], len(pairs)) for pair in pairs), "cells": cells})

    return {
        "head": _head_line(tpl, values),
        "rows": rows,
        "grid_cols": max_pairs * 2,
    }


def _load_docs(ids: list[int]) -> list[Doc]:
    if not ids:
        return []
    found = {doc.id: doc for doc in Doc.objects.filter(id__in=ids)}
    return [found[doc_id] for doc_id in ids if doc_id in found]


def _pages(payloads: list[dict]) -> list[dict]:
    pages = []
    index = 0
    while index < len(payloads):
        pages.append({"a": payloads[index], "b": payloads[index + 1] if index + 1 < len(payloads) else None})
        index += 2
    return pages


@role_required()
def docform_picker(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    kw = (request.GET.get("kw") or "").strip()
    type_raw = (request.GET.get("type") or "").strip()
    queryset = Doc.objects.all()
    if type_raw in ("0", "1"):
        queryset = queryset.filter(type=int(type_raw))
    if kw:
        queryset = queryset.filter(DocTitle__icontains=kw)
    docs = list(queryset.order_by("-id")[:50])
    reporters = dict(
        OAUser.objects.filter(id__in=[d.Reporter for d in docs if d.Reporter]).values_list("id", "username")
    )
    rows = [
        {
            "id": doc.id,
            "title": doc.DocTitle or "",
            "reporter": reporters.get(doc.Reporter, "") or "未知记者",
            "type": 1 if _to_int(doc.type, 0) == 1 else 0,
            "date": doc.DocData.strftime("%Y-%m-%d") if doc.DocData else "",
            "status": _to_int(doc.status, 0),
        }
        for doc in docs
    ]
    templates = [
        {"id": t.id, "name": t.name or "", "paper": 1 if (t.paper or 0) == 1 else 0}
        for t in DocformTpl.objects.order_by("id")
    ]
    return render(
        request,
        "docform/picker.html",
        {
            "rows": rows,
            "kw": kw,
            "type_filter": type_raw,
            "templates": templates,
        },
    )


def _print_context(request, ids_value: list[str]):
    ids = _parse_ids(ids_value)
    if not ids:
        return None, None
    ids = ids[:100]
    tpl = _template_for(_to_int(request.GET.get("tpl"), 0))
    platforms = platform_cfg()
    docs = _load_docs(ids)
    payloads = [_build_doc_payload(doc, tpl, platforms) for doc in docs]
    return {
        "pages": _pages(payloads),
        "tpl": tpl,
        "paper": tpl["paper"],
        "count": len(payloads),
        "ids_csv": ",".join(str(doc.id) for doc in docs),
    }, docs


@role_required()
def docform_print(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("/docform/")
    context["offline"] = (request.GET.get("dl") or "") == "1"
    response = render(request, "docform/print.html", context)
    if context["offline"]:
        name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.html"
        name = SAFE_FILENAME.sub("_", name)
        response["Content-Disposition"] = f"attachment; filename=\"docform.html\"; filename*=UTF-8''{quote(name)}"
    return response


def _plain(text: str) -> str:
    return html.unescape(TAG_RE.sub(" ", text or "")).strip()


@role_required()
def docform_xlsx(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("/docform/")

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.pagebreak import Break

    tpl = context["tpl"]
    pages = context["pages"]
    payloads = [
        payload
        for page in pages
        for payload in (page["a"], page["b"])
        if payload is not None
    ]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "审播单"
    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    label_fill = PatternFill("solid", fgColor="F2F2F2")
    row_number = 1

    for payload_index, payload in enumerate(payloads):
        grid_cols = payload["grid_cols"]
        sheet.merge_cells(start_row=row_number, start_column=1, end_row=row_number, end_column=grid_cols)
        cell = sheet.cell(row=row_number, column=1, value=payload["head"])
        cell.font = Font(name="宋体", size=15, bold=True)
        cell.alignment = center
        cell.border = border
        sheet.row_dimensions[row_number].height = 30
        row_number += 1
        for row in payload["rows"]:
            col_index = 1
            for item in row["cells"]:
                label_cell = sheet.cell(row=row_number, column=col_index, value=item["label"])
                label_cell.font = Font(name="宋体", size=11, bold=True)
                label_cell.alignment = center
                label_cell.border = border
                label_cell.fill = label_fill
                col_index += 1
                end_col = col_index + item["colspan"] - 1
                if end_col > col_index:
                    sheet.merge_cells(start_row=row_number, start_column=col_index, end_row=row_number, end_column=end_col)
                value_cell = sheet.cell(row=row_number, column=col_index, value=_plain(item["value"]))
                value_cell.font = Font(name="宋体", size=11)
                value_cell.alignment = left
                value_cell.border = border
                col_index = end_col + 1
            sheet.row_dimensions[row_number].height = max(20, row["height"] * 0.75)
            row_number += 1
        if payload_index < len(payloads) - 1:
            sheet.row_breaks.append(Break(id=row_number - 1))
        row_number += 1

    max_grid = max((payload["grid_cols"] for payload in payloads), default=2)
    widths = {1: 18, 2: 30}
    for index in range(1, max_grid + 1):
        sheet.column_dimensions[get_column_letter(index)].width = widths.get(index, 16)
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
    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.xlsx"
    name = SAFE_FILENAME.sub("_", name) or "审播单.xlsx"
    response = HttpResponse(
        stream.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f"attachment; filename=\"docform.xlsx\"; filename*=UTF-8''{quote(name)}"
    return response
