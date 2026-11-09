"""审播单（v2）：稿件多选、A5 对切打印视图、HTML 下载与 openpyxl XLSX 导出。

版式语义沿用旧站：每张 A4 放两篇（横向左右、纵向上下），虚线为切割参考；
行定义来自 docform_tpl.rowdef（`标签|取值键`，同行多组用 `;` 分隔）。
打印页的「就地快速编辑」（旧站 docmeta_edit.asp）由 docform_meta + docform_edit.js 承担。
"""

from __future__ import annotations

import html
import io
import re
from datetime import date, datetime, time
from pathlib import Path

from django.db import connection, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from core import doclist
from core import office_pdf
from core.decorators import require_perm, role_required
from core import rbac
from core import htmlsan
from core.http_utils import (
    DOCX_CONTENT_TYPE,
    attachment_response,
    clean_filename,
    inline_pdf_response,
    set_attachment,
    xlsx_response,
)
from core.models import Doc, DocReporter, DocTag, DocformTpl, OAUser, OutputTpl, Tag
from core.docx_template import DocxTemplateError, build_builtin_docx, fill_docx
from core.template_files import resolve_template_path
from core.siteconfig import site_name
from core.tagconfig import platform_cfg
from core.common import DATE_RE, parse_ids, prefix_text, to_int, user_exists
from core.tpldefault import get_default_id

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

def _parse_digits(raw) -> int:
    text = str(raw or "").strip()
    if not text or len(text) > 9 or not text.isdigit():
        return -1
    return int(text)

def _parse_date_strict(raw) -> date | None:
    text = str(raw or "").strip()
    match = DATE_RE.match(text)
    if not match:
        return None
    try:
        return date(*(int(x) for x in match.groups()))
    except ValueError:
        return None

def _editor_guard(request):
    """审播单打印页的就地编辑/元数据修改：需要 docform.meta 权限。"""
    return require_perm(request, "docform.meta")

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
        # 未指定模板 → 用「设为默认」的那套；没有再回退到第一条
        default_id = get_default_id("docform")
        tpl = DocformTpl.objects.filter(pk=default_id).first() if default_id else None
    if tpl is None:
        tpl = DocformTpl.objects.order_by("id").first()
    return _template_payload(tpl)

def _doc_tags(doc_id: int) -> tuple[str, int, list[str], list[int]]:
    type_name = ""
    type_id = 0
    columns: list[str] = []
    column_ids: list[int] = []
    with connection.cursor() as cur:
        cur.execute(
            "SELECT t.id, t.name, t.kind FROM doc_tags dt INNER JOIN tags t ON t.id = dt.tags_id "
            "WHERE dt.doc_id=%s ORDER BY t.kind, t.id",
            [doc_id],
        )
        for tag_id, name, kind in cur.fetchall():
            kind = to_int(kind, 3)
            if kind == 2 and not type_name:
                type_name = name or ""
                type_id = int(tag_id)
            elif kind != 1:
                columns.append(name or "")
                column_ids.append(int(tag_id))
    return type_name, type_id, columns, column_ids

def _doc_values(
    doc: Doc,
    tpl: dict,
    platform_names: dict[int, str],
) -> dict[str, str]:
    main_id = doc.Reporter or 0
    main_name = OAUser.objects.filter(pk=main_id).values_list("username", flat=True).first() or ""
    cos: list[str] = []
    coop_ids: list[int] = []
    if doc.Reporter:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT dr.user_id, u.username FROM doc_reporters dr "
                "INNER JOIN oauser u ON u.id = dr.user_id "
                "WHERE dr.doc_id=%s AND dr.user_id <> %s ORDER BY dr.user_id",
                [doc.id, doc.Reporter],
            )
            for uid, name in cur.fetchall():
                coop_ids.append(int(uid))
                if name:
                    cos.append(name)
    else:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT dr.user_id, u.username FROM doc_reporters dr "
                "INNER JOIN oauser u ON u.id = dr.user_id "
                "WHERE dr.doc_id=%s ORDER BY dr.user_id",
                [doc.id],
            )
            for uid, name in cur.fetchall():
                coop_ids.append(int(uid))
                if name:
                    cos.append(name)

    reporter = "、".join([name for name in [main_name, *cos] if name])
    doc_type = 1 if to_int(doc.type, 0) == 1 else 0
    type_tag, type_id, col_tags, col_ids = _doc_tags(doc.id)
    prefix = prefix_text(tpl["titleprefix"], platform_names[doc_type], type_tag, "、".join(col_tags))
    title_show = prefix + (doc.DocTitle or "")
    tag_values = [name for name in [type_tag, *col_tags] if name]
    status = to_int(doc.status, 0)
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
        "content": htmlsan.clean(doc.DocContent or ""),
        "rep_uid": doc.Reporter or 0,
        "rep_main": main_name,
        "rep_sub_ids": ",".join(str(uid) for uid in coop_ids),
        "tag_ids": ",".join(str(tag_id) for tag_id in [type_id, *col_ids] if tag_id),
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
                    "editable": key in ("title", "gjdata", "status", "doctype", "reporter", "tags"),
                    "data_doc": doc.id,
                    "data_k": key,
                    "data_raw": values["title_raw"] if key == "title" else "",
                    "data_uid": str(values["rep_uid"]) if key == "reporter" else "",
                    "data_repmain": values["rep_main"] if key == "reporter" else "",
                    "data_subs": values["rep_sub_ids"] if key == "reporter" else "",
                    "data_tids": values["tag_ids"] if key == "tags" else "",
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

@require_POST
@role_required()
def docform_meta(request):
    """审播单打印页快速编辑：只改稿件元数据，绝不触碰 DocContent。"""
    if not rbac.has_perm(request.user, "docform.meta"):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)

    n = to_int(request.POST.get("n"), 0)
    if n < 1 or n > 100:
        return JsonResponse({"ok": False, "msg": "一次最多保存 100 篇"})

    rows = []
    for index in range(n):
        doc_id = _parse_digits(request.POST.get(f"i{index}"))
        if doc_id <= 0:
            return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行缺少稿件标识，请刷新页面后重试"})
        title = (request.POST.get(f"t{index}") or "").strip()[:200]
        gj_raw = (request.POST.get(f"g{index}") or "").strip()
        status_raw = (request.POST.get(f"s{index}") or "").strip()
        type_raw = (request.POST.get(f"y{index}") or "").strip()
        rm_raw = (request.POST.get(f"rm{index}") or "").strip()
        rc_raw = (request.POST.get(f"rc{index}") or "").strip()
        tt_raw = (request.POST.get(f"tt{index}") or "").strip()
        tc_raw = (request.POST.get(f"tc{index}") or "").strip()

        gjdate = None
        if gj_raw:
            gjdate = _parse_date_strict(gj_raw)
            if gjdate is None:
                return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行播出时间格式无效（应为 yyyy-mm-dd）"})
        if status_raw and status_raw not in ("0", "1", "2"):
            return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行审稿状态取值无效"})
        if type_raw and type_raw not in ("0", "1"):
            return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行稿件类型取值无效"})

        main_uid = 0
        if rm_raw:
            main_uid = _parse_digits(rm_raw)
            if main_uid < 0:
                return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行主记者标识无效"})
            if main_uid > 0 and not user_exists(main_uid):
                return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行所选主记者不存在"})
        sub_ids = []
        for chunk in rc_raw.split(","):
            uid = _parse_digits(chunk)
            if not chunk.strip():
                continue
            if uid <= 0:
                return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行合作记者标识无效"})
            if uid not in sub_ids:
                sub_ids.append(uid)
        for uid in sub_ids:
            if not user_exists(uid):
                return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行所选合作记者不存在"})

        type_tag_id = 0
        column_tag_ids = []
        if tt_raw:
            type_tag_id = _parse_digits(tt_raw)
            if type_tag_id < 0:
                return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行类型标签标识无效"})
        for chunk in tc_raw.split(","):
            tag_id = _parse_digits(chunk)
            if not chunk.strip():
                continue
            if tag_id <= 0:
                return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行专栏标签标识无效"})
            if tag_id not in column_tag_ids:
                column_tag_ids.append(tag_id)

        if type_tag_id > 0:
            tag = Tag.objects.filter(pk=type_tag_id).first()
            if tag is None or to_int(tag.kind, 3) != 2:
                return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行所选类型标签不存在或分类不符"})
        for tag_id in column_tag_ids:
            tag = Tag.objects.filter(pk=tag_id).first()
            if tag is None or to_int(tag.kind, 3) != 3:
                return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行所含专栏标签不存在或分类不符"})

        has_rep = bool(rm_raw)
        has_tags = bool(tt_raw) or bool(tc_raw)
        if not any((title, gj_raw, status_raw, type_raw, has_rep, has_tags)):
            return JsonResponse({"ok": False, "msg": f"第 {index + 1} 行没有可更新的字段"})

        rows.append(
            {
                "id": doc_id,
                "title": title,
                "gjdate": gjdate,
                "status": int(status_raw) if status_raw else None,
                "type": int(type_raw) if type_raw else None,
                "main_uid": main_uid,
                "has_rep": has_rep,
                "sub_ids": sub_ids,
                "has_tags": has_tags,
                "type_tag_id": type_tag_id,
                "column_tag_ids": column_tag_ids,
            }
        )

    saved = 0
    fail = 0
    for row in rows:
        try:
            with transaction.atomic():
                doc = Doc.objects.filter(pk=row["id"]).first()
                if doc is None:
                    fail += 1
                    continue
                old_main = to_int(doc.Reporter, 0)
                updates = {}
                if row["title"]:
                    updates["DocTitle"] = row["title"]
                if row["gjdate"]:
                    updates["gjdata"] = datetime.combine(row["gjdate"], time.min)
                if row["status"] is not None:
                    updates["status"] = row["status"]
                    updates["modder"] = request.user.id
                    updates["modtime"] = datetime.combine(date.today(), time.min)
                if row["type"] is not None:
                    updates["type"] = row["type"]
                if row["has_rep"] and row["main_uid"] > 0:
                    updates["Reporter"] = row["main_uid"]
                if updates:
                    Doc.objects.filter(pk=row["id"]).update(**updates)

                if row["has_rep"]:
                    final_main = row["main_uid"] if row["main_uid"] > 0 else old_main
                    current = set(
                        DocReporter.objects.filter(doc_id=row["id"]).values_list(
                            "user_id", flat=True
                        )
                    )
                    want = set(row["sub_ids"])
                    if final_main > 0:
                        want.add(final_main)
                    if old_main > 0:
                        want.add(old_main)
                    stale = current - want
                    if stale:
                        DocReporter.objects.filter(
                            doc_id=row["id"], user_id__in=stale
                        ).delete()
                    new_uids = sorted(want - current)
                    if new_uids:
                        DocReporter.objects.bulk_create(
                            [DocReporter(doc_id=row["id"], user_id=uid)
                             for uid in new_uids],
                            ignore_conflicts=True,
                        )

                if row["has_tags"]:
                    type_ids = list(
                        Tag.objects.filter(kind=2).values_list("id", flat=True)
                    )
                    column_ids = list(
                        Tag.objects.filter(kind=3).values_list("id", flat=True)
                    )
                    DocTag.objects.filter(
                        doc_id=row["id"], tag_id__in=type_ids
                    ).delete()
                    DocTag.objects.filter(
                        doc_id=row["id"], tag_id__in=column_ids
                    ).delete()
                    new_tags: list[int] = []
                    if row["type_tag_id"] > 0:
                        new_tags.append(row["type_tag_id"])
                    new_tags.extend(row["column_tag_ids"])
                    if new_tags:
                        with connection.cursor() as cur:
                            for tag_id in new_tags:
                                cur.execute(
                                    "INSERT INTO doc_tags (doc_id,tags_id) VALUES (%s,%s)",
                                    [row["id"], tag_id],
                                )
            saved += 1
        except Exception:  # noqa: BLE001 —— 单行失败不阻断其余行
            fail += 1

    if saved == 0:
        return JsonResponse({"ok": False, "msg": "保存未成功（稿件可能已被删除），请刷新页面重试"})
    response = JsonResponse({"ok": True, "saved": saved, "fail": fail})
    response["Cache-Control"] = "no-store"
    return response

def _picker_filters(kw: str, type_raw: str, status_raw: str, gjdate) -> list[str]:
    """审播单选择页的「已生效条件」摘要。"""
    items = []
    if kw:
        items.append("关键字：%s" % kw)
    if type_raw in ("0", "1"):
        items.append("类型：%s" % ("标准" if type_raw == "0" else "新媒"))
    if status_raw in ("0", "1", "2"):
        items.append("状态：%s" % {"0": "未审", "1": "已通过", "2": "未通过"}[status_raw])
    if gjdate:
        items.append("播出日期：%s" % gjdate.strftime("%Y-%m-%d"))
    return items


@role_required()
def docform_picker(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    kw = (request.GET.get("kw") or "").strip()
    type_raw = (request.GET.get("type") or "").strip()
    status_raw = (request.GET.get("status") or "").strip()
    gjdate = _parse_date_strict(request.GET.get("gj"))
    queryset = Doc.objects.all().filter(doclist.pool_q())
    if type_raw in ("0", "1"):
        queryset = queryset.filter(type=int(type_raw))
    if status_raw in ("0", "1", "2"):
        queryset = queryset.filter(status=int(status_raw))
    if gjdate is not None:
        queryset = queryset.filter(gjdata__date=gjdate)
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
            "type": 1 if to_int(doc.type, 0) == 1 else 0,
            "date": doc.DocData.strftime("%Y-%m-%d") if doc.DocData else "",
            "status": to_int(doc.status, 0),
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
            "status_filter": status_raw if status_raw in ("0", "1", "2") else "",
            "gjdate": gjdate.strftime("%Y-%m-%d") if gjdate else "",
            "templates": templates,
            "active_filters": _picker_filters(kw, type_raw, status_raw, gjdate),
            "adv_active": bool(type_raw or status_raw or gjdate),
            "adv_count": sum(1 for value in (type_raw, status_raw, gjdate) if value),
        },
    )

def _file_tpls(fmt: str) -> list[dict]:
    return [
        {"id": tpl.id, "name": tpl.name or "", "default": tpl.is_default}
        for tpl in OutputTpl.objects.filter(kind="docform", fmt=fmt).order_by(
            "-is_default", "id"
        )
    ]


def _file_tpl_id(request, fmt: str) -> int:
    """导出参数里选的模板 id；未选或不属于该格式时返回 0（走默认解析）。"""
    param = "xlsx_tpl" if fmt == "xlsx" else "docx_tpl"
    pk = to_int(request.GET.get(param), 0)
    if pk <= 0:
        return 0
    return pk if OutputTpl.objects.filter(pk=pk, kind="docform", fmt=fmt).exists() else 0


def _file_template_path(request, fmt: str) -> Path | None:
    pk = _file_tpl_id(request, fmt)
    if pk > 0:
        tpl = OutputTpl.objects.filter(pk=pk, kind="docform", fmt=fmt).first()
        if tpl and tpl.file:
            try:
                path = Path(tpl.file.path)
            except (NotImplementedError, ValueError):
                path = None
            if path is not None and path.exists():
                return path
    return resolve_template_path("docform", fmt)


def _print_context(request, ids_value: list[str]):
    ids = parse_ids(ids_value)
    if not ids:
        return None, None
    ids = ids[:100]
    tpl = _template_for(to_int(request.GET.get("tpl"), 0))
    platforms = platform_cfg()
    docs = _load_docs(ids)
    payloads = [_build_doc_payload(doc, tpl, platforms) for doc in docs]
    return {
        "pages": _pages(payloads),
        "tpl": tpl,
        "paper": tpl["paper"],
        "count": len(payloads),
        "ids_csv": ",".join(str(doc.id) for doc in docs),
        "docx_tpls": _file_tpls("docx"),
        "xlsx_tpls": _file_tpls("xlsx"),
        "docx_tpl_id": _file_tpl_id(request, "docx"),
        "xlsx_tpl_id": _file_tpl_id(request, "xlsx"),
    }, docs

@role_required()
def docform_print(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("docform_picker")
    context["offline"] = (request.GET.get("dl") or "") == "1"
    context["pdf_available"] = office_pdf.available()
    if not context["offline"]:
        context["users_data"] = [
            {"id": u.id, "name": u.username or ""}
            for u in OAUser.objects.order_by("username")[:200]
        ]
        context["tags_data"] = {
            "type": [
                {"id": t.id, "name": t.name or ""}
                for t in Tag.objects.filter(kind=2).order_by("name")[:100]
            ],
            "col": [
                {"id": t.id, "name": t.name or ""}
                for t in Tag.objects.filter(kind=3).order_by("name")[:200]
            ],
        }
    response = render(request, "docform/print.html", context)
    if context["offline"]:
        name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.html"
        set_attachment(response, clean_filename(name, "html", fallback="审播单.html"))
    return response

def _plain(text: str) -> str:
    return html.unescape(TAG_RE.sub(" ", text or "")).strip()


def _docform_items(context: dict, docs) -> list[dict]:
    """把稿件整理成文件模板条目令牌；Word / Excel 共用同一字段契约。"""
    tpl = context["tpl"]
    platforms = platform_cfg()
    names = {key: value[0] for key, value in platforms.items()}
    items = []
    for index, doc in enumerate(docs, start=1):
        values = _doc_values(doc, tpl, names)
        items.append({
            "{i_seq}": str(index),
            "{i_title}": values["title_raw"],
            "{i_title_full}": values["title"],
            "{i_reporter}": values["reporter"],
            "{i_gjdate}": values["gjdata"],
            "{i_doctype}": values["doctype"],
            "{i_type}": names.get(int(doc.type or 0), "标准"),
            "{i_tags}": values["tags"],
            "{i_status}": values["status"],
            "{i_docid}": values["docid"],
            "{i_content}": _plain(values["content"]),
        })
    return items


ITEM_TOKENS = (
    "{i_seq}", "{i_title}", "{i_title_full}", "{i_reporter}", "{i_gjdate}",
    "{i_doctype}", "{i_type}", "{i_tags}", "{i_status}", "{i_docid}", "{i_content}",
)


def _fill_sheet_tokens(sheet, values: dict[str, str]) -> None:
    """替换整张表里的字符串令牌；合并区域的非左上角单元格不可写，直接跳过。"""
    from openpyxl.cell.cell import MergedCell

    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell, MergedCell) or not isinstance(cell.value, str):
                continue
            text = cell.value
            for key, value in values.items():
                text = text.replace(key, value)
            if text != cell.value:
                cell.value = text


def _token_rows(sheet) -> list[int]:
    return [
        row_index
        for row_index in range(1, sheet.max_row + 1)
        if any(
            isinstance(sheet.cell(row=row_index, column=col_index).value, str)
            and "{i_" in sheet.cell(row=row_index, column=col_index).value
            for col_index in range(1, sheet.max_column + 1)
        )
    ]


ITEM_TOKEN_RE = re.compile(r"\{i_[A-Za-z0-9_]+\}")


def _content_lines(sheet) -> tuple[set[int], set[int]]:
    """返回有内容或有合并区域的占用行、列；空行/空列可作为槽位分隔线。"""
    used_rows: set[int] = set()
    used_cols: set[int] = set()
    for row in sheet.iter_rows():
        for cell in row:
            if cell.value is not None:
                used_rows.add(cell.row)
                used_cols.add(cell.column)
    for rng in sheet.merged_cells.ranges:
        used_rows.update(range(rng.min_row, rng.max_row + 1))
        used_cols.update(range(rng.min_col, rng.max_col + 1))
    return used_rows, used_cols


def _line_bands(used: set[int]) -> dict[int, int]:
    """把连续占用行/列归为一个带；用于区分并排或上下排布的区域。"""
    bands: dict[int, int] = {}
    index = -1
    previous = None
    for line in sorted(used):
        if previous is None or line != previous + 1:
            index += 1
        bands[line] = index
        previous = line
    return bands


def _slot_cells(sheet) -> list[list[tuple[int, int]]]:
    """识别同一工作表内的多个填充区域（槽位）。

    以出现次数最多的条目令牌为锚点，按「占用行带 / 占用列带」区分槽位；
    同带内重复的锚点视为同一槽位的多字段，不会误拆。
    """
    from openpyxl.cell.cell import MergedCell

    cells: list[tuple[int, int]] = []
    tokens: dict[str, list[tuple[int, int]]] = {}
    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell, MergedCell) or not isinstance(cell.value, str):
                continue
            if "{i_" not in cell.value:
                continue
            position = (cell.row, cell.column)
            cells.append(position)
            for token in ITEM_TOKEN_RE.findall(cell.value):
                tokens.setdefault(token, []).append(position)
    if not cells:
        return []

    used_rows, used_cols = _content_lines(sheet)
    row_bands = _line_bands(used_rows)
    col_bands = _line_bands(used_cols)
    anchor_token = max(tokens, key=lambda name: len(tokens[name]))
    anchor_groups: dict[tuple[int, int], tuple[int, int]] = {}
    for row, col in tokens[anchor_token]:
        anchor_groups.setdefault((row_bands.get(row, -1), col_bands.get(col, -1)), (row, col))
    if len(anchor_groups) <= 1:
        return [cells]

    anchors = list(anchor_groups.values())
    groups: list[list[tuple[int, int]]] = [[] for _ in anchors]
    key_to_slot = {key: index for index, key in enumerate(anchor_groups)}
    for row, col in cells:
        key = (row_bands.get(row, -1), col_bands.get(col, -1))
        slot = key_to_slot.get(key)
        if slot is None:
            slot = min(
                range(len(anchors)),
                key=lambda i: (anchors[i][0] - row) ** 2 + (anchors[i][1] - col) ** 2,
            )
        groups[slot].append((row, col))
    return groups


def _fill_cells(sheet, cells: list[tuple[int, int]], values: dict[str, str]) -> None:
    from openpyxl.cell.cell import MergedCell

    for row, col in cells:
        cell = sheet.cell(row=row, column=col)
        if isinstance(cell, MergedCell) or not isinstance(cell.value, str):
            continue
        text = cell.value
        for key, value in values.items():
            text = text.replace(key, value)
        if text != cell.value:
            cell.value = text


def _row_signature(sheet, row: int) -> tuple:
    """一行内条目令牌的排布签名；相同签名说明是同一版式的重复预留行。

    只比令牌本身，不比周围固定文字，避免行号等模板文字造成误判。
    """
    return tuple(
        (col, tuple(ITEM_TOKEN_RE.findall(value)))
        for col in range(1, sheet.max_column + 1)
        for value in [sheet.cell(row=row, column=col).value]
        if isinstance(value, str) and "{i_" in value
    )


def _is_list_rows(sheet, rows: list[int]) -> bool:
    """连续且版式完全相同的多行令牌 → 列表式预留行（每行一篇）。"""
    if len(rows) < 2:
        return False
    if rows[-1] - rows[0] + 1 != len(rows):
        return False
    first = _row_signature(sheet, rows[0])
    return bool(first) and all(_row_signature(sheet, row) == first for row in rows[1:])


def _insert_like_rows(sheet, source_row: int, count: int) -> None:
    """在模板行后复制 count 行（含样式、行高与横向合并），供列表式扩容。"""
    if count <= 0:
        return
    from copy import copy

    from openpyxl.cell.cell import MergedCell

    sheet.insert_rows(source_row + 1, count)
    max_col = sheet.max_column
    height = sheet.row_dimensions[source_row].height
    row_merges = [
        rng for rng in sheet.merged_cells.ranges
        if rng.min_row == source_row and rng.max_row == source_row
    ]
    for step in range(1, count + 1):
        target = source_row + step
        if height is not None:
            sheet.row_dimensions[target].height = height
        for col in range(1, max_col + 1):
            src = sheet.cell(row=source_row, column=col)
            dst = sheet.cell(row=target, column=col)
            if isinstance(dst, MergedCell):
                continue
            dst.value = src.value
            dst.font = copy(src.font)
            dst.fill = copy(src.fill)
            dst.border = copy(src.border)
            dst.alignment = copy(src.alignment)
            dst.protection = copy(src.protection)
            dst.number_format = src.number_format
        for rng in row_merges:
            sheet.merge_cells(
                start_row=target, start_column=rng.min_col,
                end_row=target, end_column=rng.max_col,
            )


def _docform_xlsx_from_template(context: dict, docs, path) -> bytes:
    """按条目令牌填充外部 XLSX 模板，保留字体/边框/填充/行高/合并单元格。

    单条令牌行 / 连续同版式多行 → 列表式：一篇一行，预留空行保留并清空令牌。
    单区域多行不同版式 → 表单式：一篇一张工作表。
    同表多区域（槽位）→ 按篇填槽位，一张表放多篇，超出时复制整表。
    合并区域的非左上角单元格（MergedCell）不写入，避免 xlsx 只读属性报错。
    """
    from copy import copy

    from openpyxl import load_workbook

    from core.siteconfig import site_name

    workbook = load_workbook(path)
    sheet = workbook.worksheets[0]
    head = {
        "{sitename}": site_name(),
        "{date}": datetime.now().strftime("%Y-%m-%d"),
        "{count}": str(context.get("count") or len(docs)),
        "{tplname}": (context.get("tpl") or {}).get("name", ""),
    }
    items = _docform_items(context, docs)
    slots = _slot_cells(sheet)

    if len(slots) > 1:
        # 多槽位模板（如 A5 对切）：一张表放多篇，超出时按页复制整表。
        pages = max((len(items) + len(slots) - 1) // len(slots), 1)
        sheets = [sheet]
        sheets.extend(workbook.copy_worksheet(sheet) for _ in range(pages - 1))
        blank = {key: "" for key in ITEM_TOKENS}
        for page, target in enumerate(sheets):
            _fill_sheet_tokens(target, head)
            for slot, cell_group in enumerate(slots):
                item_index = page * len(slots) + slot
                values = items[item_index] if item_index < len(items) else blank
                _fill_cells(target, cell_group, values)
            target.title = "审播单%d" % (page + 1)
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    marker_rows = _token_rows(sheet)
    if _is_list_rows(sheet, marker_rows):
        # 列表式预留行：每个预留行放一篇；不足时保留空行并清空令牌，不复制整表。
        _fill_sheet_tokens(sheet, head)
        reserve = len(marker_rows)
        need = max(len(items), reserve)
        if need > reserve:
            _insert_like_rows(sheet, marker_rows[-1], need - reserve)
        blank = {key: "" for key in ITEM_TOKENS}
        columns = list(range(1, sheet.max_column + 1))
        for index in range(need):
            row = marker_rows[0] + index
            values = items[index] if index < len(items) else blank
            _fill_cells(sheet, [(row, col) for col in columns], values)
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()
    if len(marker_rows) > 1:
        # 表单式模板：一篇一张工作表，整表替换，天然保留合并与版式。
        sheets = [sheet]
        sheets.extend(workbook.copy_worksheet(sheet) for _ in range(max(len(items) - 1, 0)))
        for index, target in enumerate(sheets):
            values = dict(head)
            if index < len(items):
                values.update(items[index])
            _fill_sheet_tokens(target, values)
            target.title = "审播单%d" % (index + 1)
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    _fill_sheet_tokens(sheet, head)
    if not marker_rows:
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    marker = marker_rows[0]
    max_col = sheet.max_column
    templates = [sheet.cell(row=marker, column=c).value for c in range(1, max_col + 1)]
    styles = []
    for c in range(1, max_col + 1):
        cell = sheet.cell(row=marker, column=c)
        styles.append({
            "font": copy(cell.font),
            "fill": copy(cell.fill),
            "border": copy(cell.border),
            "alignment": copy(cell.alignment),
            "number_format": cell.number_format,
        })
    height = sheet.row_dimensions[marker].height
    marker_merges = [
        (rng.min_col, rng.max_col)
        for rng in sheet.merged_cells.ranges
        if rng.min_row == marker and rng.max_row == marker
    ]

    need = max(len(items), 1)
    if need > 1:
        sheet.insert_rows(marker + 1, need - 1)
        for row in range(marker + 1, marker + need):
            for min_col, max_col in marker_merges:
                sheet.merge_cells(
                    start_row=row, start_column=min_col, end_row=row, end_column=max_col)
    blank = {key: "" for key in ITEM_TOKENS}

    from openpyxl.cell.cell import MergedCell

    for index in range(need):
        row = marker + index
        values = items[index] if index < len(items) else blank
        if height:
            sheet.row_dimensions[row].height = height
        for c in range(1, max_col + 1):
            cell = sheet.cell(row=row, column=c)
            if isinstance(cell, MergedCell):
                continue
            template_value = templates[c - 1]
            if isinstance(template_value, str):
                text = template_value
                for key, value in values.items():
                    text = text.replace(key, value)
                cell.value = text
            else:
                cell.value = template_value
            style = styles[c - 1]
            cell.font = copy(style["font"])
            cell.fill = copy(style["fill"])
            cell.border = copy(style["border"])
            cell.alignment = copy(style["alignment"])
            cell.number_format = style["number_format"]

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _docform_docx_bytes(context: dict, docs: list[Doc], path: Path | None = None) -> bytes:
    """当前稿件按 Word 文件模板填充；模板缺失或损坏时回退内置版式。"""
    header = {
        "{sitename}": site_name(),
        "{date}": datetime.now().strftime("%Y-%m-%d"),
        "{count}": str(context["count"]),
        "{tplname}": (context.get("tpl") or {}).get("name", ""),
        "{generated_at}": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    items = _docform_items(context, docs)
    if path is None:
        path = resolve_template_path("docform", "docx")
    source = path.read_bytes() if path is not None and path.exists() else build_builtin_docx("docform")
    try:
        return fill_docx(source, header, items)
    except DocxTemplateError:
        return fill_docx(build_builtin_docx("docform"), header, items)


@role_required()
def docform_docx(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("docform_picker")

    data = _docform_docx_bytes(context, docs, _file_template_path(request, "docx"))
    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.docx"
    return attachment_response(
        data, clean_filename(name, "docx", fallback="审播单.docx"), DOCX_CONTENT_TYPE)


@role_required()
def docform_pdf(request):
    """把填充后的 Word 模板转成 PDF，供浏览器内预览或直接打印（F3）。"""
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("docform_picker")

    try:
        pdf = office_pdf.convert_to_pdf(
            _docform_docx_bytes(context, docs, _file_template_path(request, "docx")), ".docx")
    except office_pdf.PdfConversionError as exc:
        return HttpResponse(str(exc), status=503, content_type="text/plain; charset=utf-8")
    name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.pdf"
    return inline_pdf_response(pdf, clean_filename(name, "pdf", fallback="审播单.pdf"))


@role_required()
def docform_xlsx(request):
    denied = _editor_guard(request)
    if denied:
        return denied
    values = request.GET.getlist("ids") or [request.GET.get("ids", "")]
    context, docs = _print_context(request, values)
    if not context or not docs:
        return redirect("docform_picker")

    # 上传了 XLSX 模板就用它（列表式版式，便于在 Excel 里二次调整）；
    # 否则保持原有「A5 对切表单」内置版式。
    template_path = _file_template_path(request, "xlsx")
    if template_path is not None and template_path.exists():
        data = _docform_xlsx_from_template(context, docs, template_path)
        name = f"审播单_{datetime.now().strftime('%Y%m%d%H%M')}_{context['count']}篇.xlsx"
        return xlsx_response(data, clean_filename(name, "xlsx", fallback="审播单.xlsx"))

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
    return xlsx_response(stream.getvalue(), clean_filename(name, "xlsx", fallback="审播单.xlsx"))
