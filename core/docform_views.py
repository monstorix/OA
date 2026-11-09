"""稿件集合（审播单）：稿件拣选。

打印与 DOCX/XLSX/PDF 导出在 `core.docform_output`；两者共用 `core.docform_common`
的数据层（取值、文件模板选择）。本模块不依赖任何输出引擎。

稿件元数据（标题、记者、标签、状态等）统一回稿件库修改，审播单不再提供批量改元数据。
"""

from __future__ import annotations

from django.shortcuts import render

from core import doclist
from core.common import to_int
from core.decorators import role_required
from core.docform_common import _editor_guard, _parse_date_strict
from core.models import Doc, OAUser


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
    """打印页返回链接带入的稿件 id（逗号或重复参数）。"""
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
    return render(
        request,
        "docform/picker.html",
        {
            "rows": rows,
            "kw": kw,
            "type_filter": type_raw,
            "status_filter": status_raw if status_raw in ("0", "1", "2") else "",
            "gjdate": gjdate.strftime("%Y-%m-%d") if gjdate else "",
            "active_filters": _picker_filters(kw, type_raw, status_raw, gjdate),
            "adv_active": bool(type_raw or status_raw or gjdate),
            "adv_count": sum(1 for value in (type_raw, status_raw, gjdate) if value),
            "selected_ids": _parse_selected_ids(request),
        },
    )
