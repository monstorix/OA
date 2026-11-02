"""串联单 / 审播单模板与栏目字典管理（v2）。

对应旧站 rundown_tpl.asp 的核心管理能力，并补上 XLSX 模板上传/删除；
XLSX 填充由 rundown_views 用 openpyxl 逐格完成。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.shortcuts import redirect, render

from core.decorators import role_required
from core.models import DocformTpl, RundownCol, RundownTpl

EDITOR_ROLES = {"bj", "admin"}
COL_KEYS = ["seq", "colname", "title", "reporter", "duration", "source", "remark"]
COL_LABELS = {
    "seq": "序号",
    "colname": "栏目",
    "title": "标题",
    "reporter": "记者/编辑",
    "duration": "时长",
    "source": "来源",
    "remark": "备注",
}
SCOPES = {0: "通用", 1: "标准稿件", 2: "新媒体"}
DEFAULT_ROWDEF = (
    "稿件标题|title\n"
    "来源（记者）|reporter;播出时间|gjdata\n"
    "初审人|blank\n"
    "复审人|blank\n"
    "终审人|blank\n"
    "播音|blank;备注|blank"
)


def _is_editor(user) -> bool:
    return getattr(user, "role", "") in EDITOR_ROLES


def _to_int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def xlsx_template_path() -> Path:
    return Path(settings.MEDIA_ROOT) / "rundown_template.xlsx"


def _xlsx_info() -> dict:
    path = xlsx_template_path()
    if not path.exists():
        return {"exists": False, "size": 0, "time": ""}
    stat = path.stat()
    return {
        "exists": True,
        "size": round(stat.st_size / 1024, 1),
        "time": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
    }


def _clip(value, length: int) -> str:
    return (value or "").strip()[:length]


def _cols_from_post(post) -> str:
    selected = [key for key in COL_KEYS if post.get(f"col_{key}") == "1"]
    return ",".join(selected) if selected else ",".join(COL_KEYS)


@role_required()
def template_page(request):
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")

    message = ""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "rundown_save":
            tpl_id = _to_int(request.POST.get("id"), 0)
            name = _clip(request.POST.get("name"), 50)
            if not name:
                message = "模板名称不能为空。"
            else:
                values = {
                    "name": name,
                    "scope": min(max(_to_int(request.POST.get("scope"), 0), 0), 2),
                    "cols": _cols_from_post(request.POST),
                    "headtext": _clip(request.POST.get("headtext"), 100),
                    "signline": _clip(request.POST.get("signline"), 255) or "制作,审核",
                    "signstyle": 1 if _to_int(request.POST.get("signstyle"), 0) == 1 else 0,
                    "paper": 1 if _to_int(request.POST.get("paper"), 0) == 1 else 0,
                    "defcol": _clip(request.POST.get("defcol"), 50),
                    "titleprefix": _clip(request.POST.get("titleprefix"), 60),
                    "headprefix": 1 if _to_int(request.POST.get("headprefix"), 0) == 1 else 0,
                    "txthead": _clip(request.POST.get("txthead"), 200),
                    "txtitem": _clip(request.POST.get("txtitem"), 120),
                    "remark": _clip(request.POST.get("remark"), 255),
                }
                if tpl_id > 0:
                    RundownTpl.objects.filter(pk=tpl_id).update(**values)
                else:
                    RundownTpl.objects.create(**values)
                if values["defcol"]:
                    RundownCol.objects.get_or_create(name=values["defcol"], defaults={"sortno": 0})
                return redirect("/templates/?msg=saved")
        elif action == "rundown_delete":
            tpl_id = _to_int(request.POST.get("id"), 0)
            if tpl_id > 0:
                RundownTpl.objects.filter(pk=tpl_id).delete()
            return redirect("/templates/?msg=deleted")
        elif action == "docform_save":
            tpl_id = _to_int(request.POST.get("id"), 0)
            name = _clip(request.POST.get("name"), 50)
            rowdef = (request.POST.get("rowdef") or "").replace("\r\n", "\n").replace("\r", "\n")[:4000]
            if not name or not rowdef.strip():
                message = "审播单模板的名称与行定义均不能为空。"
            else:
                values = {
                    "name": name,
                    "headtext": _clip(request.POST.get("headtext"), 100) or "审播单",
                    "rowdef": rowdef,
                    "paper": 1 if _to_int(request.POST.get("paper"), 0) == 1 else 0,
                    "titleprefix": _clip(request.POST.get("titleprefix"), 60),
                    "headprefix": 1 if _to_int(request.POST.get("headprefix"), 0) == 1 else 0,
                    "remark": _clip(request.POST.get("remark"), 255),
                }
                if tpl_id > 0:
                    DocformTpl.objects.filter(pk=tpl_id).update(**values)
                else:
                    DocformTpl.objects.create(**values)
                return redirect("/templates/?msg=fsaved")
        elif action == "docform_delete":
            tpl_id = _to_int(request.POST.get("id"), 0)
            if tpl_id > 0:
                DocformTpl.objects.filter(pk=tpl_id).delete()
            return redirect("/templates/?msg=fdeleted")
        elif action == "col_add":
            name = _clip(request.POST.get("name"), 50)
            if name:
                RundownCol.objects.get_or_create(name=name, defaults={"sortno": 0})
            return redirect("/templates/?msg=colsaved")
        elif action == "col_delete":
            col_id = _to_int(request.POST.get("id"), 0)
            if col_id > 0:
                RundownCol.objects.filter(pk=col_id).delete()
            return redirect("/templates/?msg=coldeleted")
        elif action == "xlsx_upload":
            upload = request.FILES.get("file")
            if upload is None:
                return redirect("/templates/?msg=xlsxnone")
            if not upload.name.lower().endswith(".xlsx"):
                return redirect("/templates/?msg=xlsxtype")
            if upload.size > 8 * 1024 * 1024:
                return redirect("/templates/?msg=xlsxbig")
            try:
                from openpyxl import load_workbook

                upload.seek(0)
                load_workbook(upload, read_only=True).close()
            except Exception:  # noqa: BLE001
                return redirect("/templates/?msg=xlsxbad")
            target = xlsx_template_path()
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".uploading")
            upload.seek(0)
            with tmp.open("wb") as fh:
                for chunk in upload.chunks():
                    fh.write(chunk)
            tmp.replace(target)
            return redirect("/templates/?msg=xlsxok")
        elif action == "xlsx_delete":
            path = xlsx_template_path()
            if path.exists():
                path.unlink()
            return redirect("/templates/?msg=xlsxdel")

    edit_rd = None
    edit_id = _to_int(request.GET.get("edit_rd"), 0)
    if edit_id > 0:
        tpl = RundownTpl.objects.filter(pk=edit_id).first()
        if tpl:
            edit_rd = {
                "id": tpl.id,
                "name": tpl.name or "",
                "scope": _to_int(tpl.scope, 0),
                "cols_list": [x.strip() for x in (tpl.cols or "").split(",") if x.strip()],
                "headtext": tpl.headtext or "",
                "signline": tpl.signline or "",
                "signstyle": _to_int(tpl.signstyle, 0),
                "paper": _to_int(tpl.paper, 0),
                "defcol": tpl.defcol or "",
                "titleprefix": tpl.titleprefix or "",
                "headprefix": _to_int(tpl.headprefix, 0),
                "txthead": tpl.txthead or "",
                "txtitem": tpl.txtitem or "",
                "remark": tpl.remark or "",
            }

    edit_df = None
    edit_fid = _to_int(request.GET.get("edit_df"), 0)
    if edit_fid > 0:
        tpl = DocformTpl.objects.filter(pk=edit_fid).first()
        if tpl:
            edit_df = {
                "id": tpl.id,
                "name": tpl.name or "",
                "headtext": tpl.headtext or "",
                "rowdef": tpl.rowdef or "",
                "paper": _to_int(tpl.paper, 0),
                "titleprefix": tpl.titleprefix or "",
                "headprefix": _to_int(tpl.headprefix, 0),
                "remark": tpl.remark or "",
            }

    messages = {
        "saved": "串联单模板已保存。",
        "deleted": "串联单模板已删除（已引用它的串联单打印时会自动回退默认模板）。",
        "fsaved": "审播单模板已保存。",
        "fdeleted": "审播单模板已删除。",
        "colsaved": "栏目已登记。",
        "coldeleted": "栏目已删除。",
        "xlsxok": "XLSX 模板已上传。",
        "xlsxdel": "XLSX 模板已删除。",
        "xlsxnone": "请选择要上传的 .xlsx 文件。",
        "xlsxtype": "仅支持 .xlsx 格式（旧 .xls 请先另存为 .xlsx）。",
        "xlsxbig": "模板文件超过 8MB 上限。",
        "xlsxbad": "文件不是有效的 XLSX 工作簿。",
    }
    message = message or messages.get((request.GET.get("msg") or "").strip(), "")

    rundown_tpls = [
        {
            "id": t.id,
            "name": t.name or "",
            "scope": SCOPES.get(_to_int(t.scope, 0), "通用"),
            "cols": [COL_LABELS.get(x.strip(), x.strip()) for x in (t.cols or "").split(",") if x.strip()],
            "paper": "纵向" if _to_int(t.paper, 0) == 1 else "横向",
            "defcol": t.defcol or "",
            "remark": t.remark or "",
        }
        for t in RundownTpl.objects.order_by("id")
    ]
    docform_tpls = [
        {
            "id": t.id,
            "name": t.name or "",
            "paper": "纵向" if _to_int(t.paper, 0) == 1 else "横向",
            "rows": len([x for x in (t.rowdef or "").splitlines() if x.strip()]),
            "remark": t.remark or "",
        }
        for t in DocformTpl.objects.order_by("id")
    ]
    columns = list(RundownCol.objects.order_by("sortno", "id")[:100])

    return render(
        request,
        "templates/index.html",
        {
            "message": message,
            "rundown_tpls": rundown_tpls,
            "docform_tpls": docform_tpls,
            "columns": columns,
            "col_keys": [{"key": key, "label": COL_LABELS[key]} for key in COL_KEYS],
            "scopes": SCOPES,
            "edit_rd": edit_rd,
            "edit_df": edit_df,
            "default_cols": COL_KEYS,
            "default_rowdef": DEFAULT_ROWDEF,
            "xlsx": _xlsx_info(),
        },
    )
