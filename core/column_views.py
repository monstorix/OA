"""栏目管理：节目单与稿件共用的栏目主数据（日常内容资源）。

栏目本身不包含打印/输出配置：默认输出方案在「输出模板 → 默认版式」中维护，
避免日常数据管理与打印设计混在同一页面。
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse

from core import columns as column_service
from core import syslog
from core.common import to_int
from core.decorators import require_perm
from core.forms import ColumnAddForm, ColumnSaveForm, IdForm
from core.models import RundownCol

MESSAGES = {
    "colsaved": "栏目已添加。",
    "colsave": "栏目已保存。",
    "coldup": "栏目名称已存在。",
    "coldeleted": "栏目已删除。",
    "coldisabled": "栏目正在使用，已改为停用。",
    "colenabled": "栏目已启用。",
}


def _url(base: str, **params) -> str:
    from urllib.parse import urlencode

    data = {key: value for key, value in params.items() if value is not None}
    if not data:
        return base
    return base + ("&" if "?" in base else "?") + urlencode(data)


@login_required
def column_list(request):
    """日常栏目管理：名称、排序、启停与使用统计。"""
    denied = require_perm(request, "rundown.edit", raise_exception=True)
    if denied:
        return denied
    post_url = reverse("columns_list")
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "col_add":
            form = ColumnAddForm(request.POST)
            form.is_valid()
            name = form.cleaned_data["name"]
            if name:
                row, created = column_service.ensure_column(name)
                if created:
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.column.create",
                        summary="新增栏目「%s」" % name,
                        target_type="rundown_col", target_id=row.id,
                        target_label=name,
                    )
            return redirect(_url(post_url, msg="colsaved"))
        if action == "col_save":
            form = ColumnSaveForm(request.POST)
            if not form.is_valid():
                msg = "coldup" if form.first_error_code == "dup" else "colsave"
                return redirect(_url(post_url, msg=msg))
            data = form.cleaned_data
            row = form.row
            if row is not None and data["name"]:
                before = {"name": row.name, "sortno": row.sortno}
                try:
                    with transaction.atomic():
                        row = column_service.save_column(
                            row,
                            name=data["name"],
                            sortno=data["sortno"],
                            template_code=row.template_code,
                        )
                        changes = []
                        if before["name"] != row.name:
                            changes.append("名称「%s」→「%s」" % (before["name"], row.name))
                        if before["sortno"] != row.sortno:
                            changes.append("排序 %d → %d" % (before["sortno"], row.sortno))
                        if changes:
                            syslog.log_event(
                                actor=request.user, category="resource",
                                action="resource.column.update",
                                summary="编辑栏目「%s」：%s" % (
                                    row.name, "、".join(changes)
                                ),
                                target_type="rundown_col", target_id=row.id,
                                target_label=row.name,
                                detail={
                                    "before": before,
                                    "after": {"name": row.name, "sortno": row.sortno},
                                },
                            )
                except ValueError:
                    return redirect(_url(post_url, msg="coldup"))
            return redirect(_url(post_url, msg="colsave"))
        if action == "col_delete":
            form = IdForm(request.POST)
            form.is_valid()
            col_id = form.cleaned_data["id"]
            col = RundownCol.objects.filter(pk=col_id).first()
            msg = "coldeleted"
            if col is not None:
                col_name = col.name
                with transaction.atomic():
                    outcome = column_service.delete_column(col)
                    msg = "coldisabled" if outcome == "disabled" else "coldeleted"
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.column.%s" % outcome,
                        summary=("停用栏目「%s」" if outcome == "disabled" else "删除栏目「%s」")
                        % col_name,
                        target_type="rundown_col", target_id=col_id,
                        target_label=col_name,
                    )
            return redirect(_url(post_url, msg=msg))
        if action in ("col_enable", "col_disable"):
            form = IdForm(request.POST)
            form.is_valid()
            col = RundownCol.objects.filter(pk=form.cleaned_data["id"]).first()
            if col is not None:
                if action == "col_enable":
                    column_service.enable_column(col)
                else:
                    column_service.disable_column(col)
            return redirect(_url(post_url, msg="colenabled" if action == "col_enable" else "coldisabled"))
        return redirect(post_url)

    columns = list(RundownCol.objects.order_by("sortno", "id"))
    usage = column_service.column_usage()
    rows = [
        {
            "id": row.id,
            "name": row.name,
            "sortno": row.sortno,
            "enabled": bool(getattr(row, "enabled", True)),
            "usage": usage.get(row.name, {}).get("rundowns", 0),
            "usage_docs": usage.get(row.name, {}).get("docs", 0),
        }
        for row in columns
    ]
    return render(request, "columns/list.html", {
        "message": MESSAGES.get((request.GET.get("msg") or "").strip(), ""),
        "post_url": post_url,
        "columns": rows,
    })
