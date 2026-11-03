"""模板与栏目工作台（v2）。

对应旧站 `rundown_tpl.asp`，但按「先选单据、再选产出路径」重排：

    单据：串联单 / 审播单
    路径：自制表（决定打印/Word 版式）  或  Excel 模板（决定 XLSX 导出）

两条路径互不干扰——这是最容易误解的一点，页面上用一句话和字段对照表钉死。
XLSX 模板文件存放在 MEDIA_ROOT，填充由 `rd_common` / `docform_views` 的 openpyxl 代码完成。
"""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.urls import reverse
from django.shortcuts import redirect, render

from core.common import is_editor, to_int
from core.decorators import role_required
from core.http_utils import XLSX_CONTENT_TYPE, attachment_response
from core.models import DocformTpl, RundownCol, RundownTpl
from core.tpldefault import clear_default, get_default_id, set_default_id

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

# ---------------------------------------------------------------- XLSX 模板
XLSX_FILES = {"rundown": "rundown_template.xlsx", "docform": "docform_template.xlsx"}
XLSX_LABELS = {"rundown": "串联单", "docform": "审播单"}

# 字段对照表：页面上直接展示，用户照此改 Excel（含「复制」按钮）
XLSX_TOKENS = {
    "rundown": [
        ("单头", "{sitename}", "站点名", "那坡融媒稿件系统"),
        ("单头", "{date}", "播出日期", "2026-11-02"),
        ("单头", "{title}", "单据标题", "今日要闻串联单"),
        ("单头", "{col}", "栏目（未填则用整单栏目）", "今日要闻"),
        ("单头", "{totdur}", "总时长", "12:30"),
        ("条目行", "{i_seq}", "序号", "1"),
        ("条目行", "{i_colname}", "条目栏目", "今日要闻"),
        ("条目行", "{i_title}", "标题", "县城新区正式通车"),
        ("条目行", "{i_reporter}", "记者", "张三"),
        ("条目行", "{i_duration}", "时长", "1:20"),
        ("条目行", "{i_source}", "来源", "本台"),
        ("条目行", "{i_remark}", "备注", "—"),
    ],
    "docform": [
        ("单头", "{sitename}", "站点名", "那坡融媒稿件系统"),
        ("单头", "{date}", "生成日期", "2026-11-02"),
        ("单头", "{count}", "稿件篇数", "12"),
        ("单头", "{tplname}", "模板名称", "审播单"),
        ("条目行", "{i_seq}", "序号", "1"),
        ("条目行", "{i_title}", "标题", "县城新区正式通车"),
        ("条目行", "{i_reporter}", "记者", "张三"),
        ("条目行", "{i_gjdate}", "播出日期", "2026-11-02"),
        ("条目行", "{i_type}", "平台类型", "标准"),
        ("条目行", "{i_tags}", "标签", "民生、时政"),
        ("条目行", "{i_status}", "审稿状态", "已通过"),
    ],
}


def xlsx_template_path(kind: str = "rundown") -> Path:
    return Path(settings.MEDIA_ROOT) / XLSX_FILES.get(kind, XLSX_FILES["rundown"])


def _xlsx_info(kind: str) -> dict:
    path = xlsx_template_path(kind)
    if not path.exists():
        return {"exists": False, "size": 0, "time": "", "kind": kind}
    stat = path.stat()
    return {
        "exists": True,
        "size": round(stat.st_size / 1024, 1),
        "time": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
        "kind": kind,
    }


def build_builtin_xlsx(kind: str) -> bytes:
    """生成「带令牌的空模板」，供用户下载后调整样式与字段。

    这样「未上传模板」也不再是死路：下载内置模板 → 在 Excel 里改 → 上传，
    改的是版式，字段含义由令牌保证不变。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side

    wb = Workbook()
    ws = wb.active
    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    if kind == "rundown":
        ws["A1"] = "{sitename} 播出串联单"
        ws["A1"].font = Font(bold=True, size=14)
        ws["A2"] = "播出日期：{date}    栏目：{col}    总时长：{totdur}"
        headers = ["{i_seq}", "{i_colname}", "{i_title}", "{i_reporter}",
                   "{i_duration}", "{i_source}", "{i_remark}"]
        widths = [7, 14, 42, 11, 9, 13, 18]
        start_row = 4
    else:
        ws["A1"] = "{sitename} 审播单"
        ws["A1"].font = Font(bold=True, size=14)
        ws["A2"] = "生成日期：{date}    共 {count} 篇    模板：{tplname}"
        headers = ["{i_seq}", "{i_title}", "{i_reporter}", "{i_gjdate}",
                   "{i_type}", "{i_tags}", "{i_status}"]
        widths = [7, 42, 11, 13, 10, 18, 11]
        start_row = 4

    for index, (title, width) in enumerate(zip(headers, widths), start=1):
        cell = ws.cell(row=start_row, column=index, value=title)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border
        ws.column_dimensions[cell.column_letter].width = width
    # 再垫一行空白（带边框），提示"条目行可复制多少行都行"
    for index in range(1, len(headers) + 1):
        ws.cell(row=start_row + 1, column=index, value="").border = border

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _download(request):
    """只读下载：当前模板 / 内置模板（GET 链接，不写库）。"""
    what = (request.GET.get("download") or "").strip()
    if not what:
        return None
    kind = "docform" if "docform" in what else "rundown"
    label = XLSX_LABELS[kind]
    if what.startswith("builtin"):
        return attachment_response(build_builtin_xlsx(kind), "内置模板_%s.xlsx" % label)
    path = xlsx_template_path(kind)
    if not path.exists():
        return redirect("/templates/?doc=%s&path=xlsx&msg=nofile" % kind)
    return attachment_response(path.read_bytes(),
                               "当前模板_%s.xlsx" % label, XLSX_CONTENT_TYPE)


def _clip(value, length: int) -> str:
    return (value or "").strip()[:length]


def _copy_name(name: str) -> str:
    """复制模板时的默认名称：「原名称（副本）」，不超名称长度上限。"""
    suffix = "（副本）"
    base = (name or "").strip() or "模板"
    return (base[: max(0, 50 - len(suffix))] + suffix)[:50]


def _cols_from_post(post) -> str:
    selected = [key for key in COL_KEYS if post.get(f"col_{key}") == "1"]
    return ",".join(selected) if selected else ",".join(COL_KEYS)


def _kind(value: str | None) -> str:
    return "docform" if (value or "").strip() == "docform" else "rundown"


def _path(value: str | None) -> str:
    return "xlsx" if (value or "").strip() == "xlsx" else "table"


@role_required()
def template_page(request):
    if not is_editor(request.user):
        return redirect(reverse("docs_list") + "?denied=area")

    downloaded = _download(request)
    if downloaded is not None:
        return downloaded

    active_doc = _kind(request.GET.get("doc"))
    active_path = _path(request.GET.get("path"))
    if active_doc == "docform" and active_path == "table":
        pass  # 审播单同样支持两条路径，无需特殊处理

    back = "/templates/?doc=%s&path=%s" % (active_doc, active_path)
    message = ""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "rundown_save":
            tpl_id = to_int(request.POST.get("id"), 0)
            name = _clip(request.POST.get("name"), 50)
            if not name:
                message = "模板名称不能为空。"
            else:
                values = {
                    "name": name,
                    "scope": min(max(to_int(request.POST.get("scope"), 0), 0), 2),
                    "cols": _cols_from_post(request.POST),
                    "headtext": _clip(request.POST.get("headtext"), 100),
                    "signline": _clip(request.POST.get("signline"), 255) or "制作,审核",
                    "signstyle": 1 if to_int(request.POST.get("signstyle"), 0) == 1 else 0,
                    "paper": 1 if to_int(request.POST.get("paper"), 0) == 1 else 0,
                    "defcol": _clip(request.POST.get("defcol"), 50),
                    "titleprefix": _clip(request.POST.get("titleprefix"), 60),
                    "headprefix": 1 if to_int(request.POST.get("headprefix"), 0) == 1 else 0,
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
                return redirect(back + "&msg=saved")
        elif action == "rundown_delete":
            tpl_id = to_int(request.POST.get("id"), 0)
            if tpl_id > 0:
                RundownTpl.objects.filter(pk=tpl_id).delete()
                if get_default_id("rundown") == tpl_id:
                    clear_default("rundown")
            return redirect(back + "&msg=deleted")
        elif action == "docform_save":
            tpl_id = to_int(request.POST.get("id"), 0)
            name = _clip(request.POST.get("name"), 50)
            rowdef = (request.POST.get("rowdef") or "").replace("\r\n", "\n").replace("\r", "\n")[:4000]
            if not name or not rowdef.strip():
                message = "审播单模板的名称与行定义均不能为空。"
            else:
                values = {
                    "name": name,
                    "headtext": _clip(request.POST.get("headtext"), 100) or "审播单",
                    "rowdef": rowdef,
                    "paper": 1 if to_int(request.POST.get("paper"), 0) == 1 else 0,
                    "titleprefix": _clip(request.POST.get("titleprefix"), 60),
                    "headprefix": 1 if to_int(request.POST.get("headprefix"), 0) == 1 else 0,
                    "remark": _clip(request.POST.get("remark"), 255),
                }
                if tpl_id > 0:
                    DocformTpl.objects.filter(pk=tpl_id).update(**values)
                else:
                    DocformTpl.objects.create(**values)
                return redirect(back + "&msg=fsaved")
        elif action == "docform_delete":
            tpl_id = to_int(request.POST.get("id"), 0)
            if tpl_id > 0:
                DocformTpl.objects.filter(pk=tpl_id).delete()
                if get_default_id("docform") == tpl_id:
                    clear_default("docform")
            return redirect(back + "&msg=fdeleted")
        elif action in ("set_default", "clear_default"):
            kind = _kind(request.POST.get("kind") or active_doc)
            if action == "set_default":
                set_default_id(kind, to_int(request.POST.get("id"), 0))
                return redirect("/templates/?doc=%s&path=table&msg=defaultok" % kind)
            clear_default(kind)
            return redirect("/templates/?doc=%s&path=table&msg=defaultoff" % kind)
        elif action == "col_add":
            name = _clip(request.POST.get("name"), 50)
            if name:
                RundownCol.objects.get_or_create(name=name, defaults={"sortno": 0})
            return redirect(back + "&msg=colsaved")
        elif action == "col_delete":
            col_id = to_int(request.POST.get("id"), 0)
            if col_id > 0:
                RundownCol.objects.filter(pk=col_id).delete()
            return redirect(back + "&msg=coldeleted")
        elif action in ("xlsx_upload", "xlsx_delete"):
            kind = _kind(request.POST.get("kind") or active_doc)
            prefix = "/templates/?doc=%s&path=xlsx" % kind
            if action == "xlsx_delete":
                path = xlsx_template_path(kind)
                if path.exists():
                    path.unlink()
                return redirect(prefix + "&msg=xlsxdel")
            upload = request.FILES.get("file")
            if upload is None:
                return redirect(prefix + "&msg=xlsxnone")
            if not upload.name.lower().endswith(".xlsx"):
                return redirect(prefix + "&msg=xlsxtype")
            if upload.size > 8 * 1024 * 1024:
                return redirect(prefix + "&msg=xlsxbig")
            try:
                from openpyxl import load_workbook

                upload.seek(0)
                load_workbook(upload, read_only=True).close()
            except Exception:  # noqa: BLE001
                return redirect(prefix + "&msg=xlsxbad")
            target = xlsx_template_path(kind)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".uploading")
            upload.seek(0)
            with tmp.open("wb") as fh:
                for chunk in upload.chunks():
                    fh.write(chunk)
            tmp.replace(target)
            return redirect(prefix + "&msg=xlsxok")

    # ---------------- 表单回填（新建/编辑/复制共用同一个对话框） ----------------
    # `?copy=<id>`：字段从原模板拷过来，但 id 置 0（保存时就是新建），名称加「（副本）」，
    # 用户可以在弹层里改名后再保存。
    editing = {}
    copy_id = to_int(request.GET.get("copy"), 0)
    if active_doc == "rundown":
        edit_id = to_int(request.GET.get("edit"), 0)
        src = RundownTpl.objects.filter(pk=edit_id).first() if edit_id > 0 else None
        is_copy = False
        if src is None and copy_id > 0:
            src = RundownTpl.objects.filter(pk=copy_id).first()
            is_copy = src is not None
        editing = {
            "open": bool(src) or request.GET.get("new") == "1",
            "id": 0 if is_copy else (src.id if src else 0),
            "copy_of": (src.name or "") if is_copy else "",
            "name": _copy_name(src.name) if is_copy else ((src.name if src else "") or ""),
            "scope": to_int(src.scope, 0) if src else 0,
            "col_keys": [x.strip() for x in ((src.cols if src else "") or "").split(",") if x.strip()],
            "headtext": (src.headtext if src else "") or "",
            "signline": (src.signline if src else "") or "",
            "signstyle": to_int(src.signstyle, 0) if src else 0,
            "paper": to_int(src.paper, 0) if src else 0,
            "defcol": (src.defcol if src else "") or "",
            "titleprefix": (src.titleprefix if src else "") or "",
            "headprefix": to_int(src.headprefix, 0) if src else 0,
            "txthead": (src.txthead if src else "") or "",
            "txtitem": (src.txtitem if src else "") or "",
            "remark": (src.remark if src else "") or "",
        }
    else:
        edit_id = to_int(request.GET.get("edit"), 0)
        src = DocformTpl.objects.filter(pk=edit_id).first() if edit_id > 0 else None
        is_copy = False
        if src is None and copy_id > 0:
            src = DocformTpl.objects.filter(pk=copy_id).first()
            is_copy = src is not None
        editing = {
            "open": bool(src) or request.GET.get("new") == "1",
            "id": 0 if is_copy else (src.id if src else 0),
            "copy_of": (src.name or "") if is_copy else "",
            "name": _copy_name(src.name) if is_copy else ((src.name if src else "") or ""),
            "headtext": (src.headtext if src else "") or "审播单",
            "rowdef": (src.rowdef if src else "") or DEFAULT_ROWDEF,
            "paper": to_int(src.paper, 0) if src else 0,
            "titleprefix": (src.titleprefix if src else "") or "{type}{col}",
            "headprefix": to_int(src.headprefix, 0) if src else 0,
            "remark": (src.remark if src else "") or "",
        }

    messages = {
        "saved": "串联单模板已保存。",
        "deleted": "串联单模板已删除（已引用它的串联单打印时会自动回退默认模板）。",
        "fsaved": "审播单模板已保存。",
        "fdeleted": "审播单模板已删除。",
        "colsaved": "栏目已登记。",
        "coldeleted": "栏目已删除。",
        "xlsxok": "XLSX 模板已上传，之后的「下载 XLSX」会按该文件生成。",
        "xlsxdel": "XLSX 模板已删除，导出回退系统内置版式。",
        "xlsxnone": "请选择要上传的 .xlsx 文件。",
        "xlsxtype": "仅支持 .xlsx 格式（旧 .xls 请先另存为 .xlsx）。",
        "xlsxbig": "模板文件超过 8MB 上限。",
        "xlsxbad": "文件不是有效的 XLSX 工作簿。",
        "nofile": "当前还没有上传模板，可先「下载内置模板」作为起点。",
        "defaultok": "已设为默认模板：打印/导出未指定模板时使用它。",
        "defaultoff": "已取消默认模板，回退为第一条。",
    }
    message = message or messages.get((request.GET.get("msg") or "").strip(), "")

    rundown_tpls = [
        {
            "id": t.id,
            "name": t.name or "",
            "scope": SCOPES.get(to_int(t.scope, 0), "通用"),
            "cols": [COL_LABELS.get(x.strip(), x.strip()) for x in (t.cols or "").split(",") if x.strip()],
            "paper": "纵向" if to_int(t.paper, 0) == 1 else "横向",
            "defcol": t.defcol or "",
            "remark": t.remark or "",
        }
        for t in RundownTpl.objects.order_by("id")
    ]
    docform_tpls = [
        {
            "id": t.id,
            "name": t.name or "",
            "paper": "纵向" if to_int(t.paper, 0) == 1 else "横向",
            "rows": len([x for x in (t.rowdef or "").splitlines() if x.strip()]),
            "remark": t.remark or "",
        }
        for t in DocformTpl.objects.order_by("id")
    ]

    return render(
        request,
        "templates/index.html",
        {
            "message": message,
            "active_doc": active_doc,
            "active_path": active_path,
            "active_label": XLSX_LABELS[active_doc],
            "rundown_tpls": rundown_tpls,
            "docform_tpls": docform_tpls,
            "columns": list(RundownCol.objects.order_by("sortno", "id")[:100]),
            "col_keys": [{"key": key, "label": COL_LABELS[key]} for key in COL_KEYS],
            "scopes": SCOPES,
            "editing": editing,
            "default_rowdef": DEFAULT_ROWDEF,
            "xlsx": _xlsx_info(active_doc),
            "xlsx_other": _xlsx_info("docform" if active_doc == "rundown" else "rundown"),
            "xlsx_tokens": XLSX_TOKENS[active_doc],
            "default_id": get_default_id(active_doc),
            "col_names": [col.name for col in RundownCol.objects.order_by("sortno", "id")[:200]],
            "rowdef_keys": ["title", "reporter", "gjdata", "doctype", "tags",
                            "status", "docid", "content", "blank"],
        },
    )
