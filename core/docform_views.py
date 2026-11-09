"""稿件集合（审播单）：稿件拣选、就地编辑元数据。

打印与 DOCX/XLSX/PDF 导出在 `core.docform_output`；两者共用 `core.docform_common`
的数据层（模板装载、取值、文件模板选择）。本模块不依赖任何输出引擎。
"""

from __future__ import annotations

from datetime import date, datetime, time

from django.db import connection, transaction
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from core import doclist
from core import rbac
from core.common import to_int, user_exists
from core.decorators import role_required
from core.docform_common import (
    _editor_guard,
    _parse_date_strict,
    _parse_digits,
)
from core.models import Doc, DocReporter, DocTag, DocformTpl, OAUser, Tag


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
        rc_present = f"rc{index}" in request.POST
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
        if not any((title, gj_raw, status_raw, type_raw, has_rep, has_tags, rc_present)):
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
                "has_collab": rc_present,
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

                if row["has_collab"]:
                    final_main = row["main_uid"] if row["has_rep"] and row["main_uid"] > 0 else old_main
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


def _parse_selected_ids(request) -> list[int]:
    """打印页返回或「去校对」链接带入的稿件 id（逗号或重复参数）。"""
    ids: list[int] = []
    for chunk in request.GET.getlist("ids"):
        for part in (chunk or "").replace("，", ",").split(","):
            value = to_int(part, 0)
            if value > 0 and value not in ids:
                ids.append(value)
    return ids[:100]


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
    selected_ids = _parse_selected_ids(request)
    can_meta = rbac.has_perm(request.user, "docform.meta")
    meta_open = bool(can_meta and selected_ids and request.GET.get("meta") == "1")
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
            "selected_ids": selected_ids,
            "can_meta": can_meta,
            "meta_open": meta_open,
            "users_data": [
                {"id": u.id, "name": u.username or ""}
                for u in OAUser.objects.order_by("username")[:200]
            ] if can_meta else [],
        },
    )
