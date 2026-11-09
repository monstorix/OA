"""模板与栏目工作台（v2）。

对应旧站 `rundown_tpl.asp`，但按「先选单据、再选产出路径」重排：

    单据：串联单 / 审播单
    路径：自制表（网页打印版式）  或  文件模板（Word / Excel 外部模板）

自制表与文件模板互不锁定：文件模板当前只影响对应格式的下载，另可生成 PDF 预览/打印；
网页打印仍以自制表为默认来源，后续版本再完全解耦。
DOCX / XLSX 模板文件存放在 MEDIA_ROOT，分别由 `docx_template` / openpyxl 填充。
"""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from pathlib import Path

from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from core import office_pdf
from core.common import is_editor, to_int
from core.decorators import role_required
from core.docx_template import (
    DocxTemplateError,
    build_builtin_docx,
    fill_docx,
    inspect_docx,
)
from core.xlsx_template import XlsxTemplateError, inspect_xlsx
from core.http_utils import (
    DOCX_CONTENT_TYPE,
    XLSX_CONTENT_TYPE,
    attachment_response,
    inline_pdf_response,
)
from core.models import DocformTpl, OutputTpl, RundownCol, RundownTpl
from core.template_fields import fields as template_fields
from core.template_fields import sample_header, sample_items
from core.template_files import (
    FORMAT_LABELS,
    MAX_TEMPLATE_SIZE,
    delete_output_template,
    delete_template,
    output_templates,
    output_tpl_path,
    resolve_template,
    resolve_template_path,
    save_output_template,
    set_default_output_template,
    template_info,
    template_path,
)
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

# ---------------------------------------------------------------- 文件模板
XLSX_LABELS = {"rundown": "串联单", "docform": "审播单"}


def _file_info(kind: str, fmt: str) -> dict:
    info = template_info(kind, fmt)
    info["fmt"] = fmt
    info["fmt_label"] = FORMAT_LABELS[fmt]
    return info


def _tpl_rows(kind: str, fmt: str) -> list[dict]:
    """模板工作台列表：每套模板的名称、大小、默认与文件状态。"""
    rows = []
    for tpl in output_templates(kind, fmt):
        size, mtime, missing = 0, "", True
        path = output_tpl_path(tpl)
        if path is not None:
            stat = path.stat()
            size = round(stat.st_size / 1024, 1)
            mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            missing = False
        rows.append({
            "id": tpl.id,
            "name": tpl.name or "",
            "default": tpl.is_default,
            "size": size,
            "time": mtime,
            "missing": missing,
        })
    return rows


def _docx_check(kind: str) -> dict:
    path = resolve_template_path(kind, "docx")
    if path is None:
        return {"exists": False}
    try:
        result = inspect_docx(path.read_bytes(), kind)
    except DocxTemplateError:
        return {"exists": True, "error": "当前 DOCX 模板无法读取"}
    result["exists"] = True
    return result


def _xlsx_check(kind: str) -> dict:
    path = resolve_template_path(kind, "xlsx")
    if path is None:
        return {"exists": False}
    try:
        result = inspect_xlsx(path.read_bytes(), kind)
    except XlsxTemplateError:
        return {"exists": True, "error": "当前 XLSX 模板无法读取"}
    result["exists"] = True
    return result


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
    """只读下载：指定模板 / 当前生效模板 / 内置模板 / 试用填充（GET 链接，不写库）。"""
    what = (request.GET.get("download") or "").strip()
    if not what:
        return None
    kind = _kind(request.GET.get("doc") or ("docform" if "docform" in what else None))
    fmt = _fmt(request.GET.get("fmt") or ("docx" if "docx" in what else None))
    label = XLSX_LABELS[kind]
    if what.startswith("builtin"):
        if fmt == "docx":
            data = build_builtin_docx(kind)
            return attachment_response(data, "内置模板_%s.docx" % label, DOCX_CONTENT_TYPE)
        return attachment_response(build_builtin_xlsx(kind), "内置模板_%s.xlsx" % label,
                                   XLSX_CONTENT_TYPE)

    tpl = None
    if what.startswith(("tpl-", "test-tpl-", "testpdf-tpl-")):
        tpl = OutputTpl.objects.filter(pk=to_int(what.rsplit("-", 1)[-1], 0)).first()
        if tpl is None:
            return redirect("/templates/?doc=%s&path=file&fmt=%s&msg=nofile" % (kind, fmt))
        kind, fmt, label = tpl.kind, tpl.fmt, XLSX_LABELS.get(tpl.kind, "模板")

    path = output_tpl_path(tpl) if tpl is not None else resolve_template(kind, fmt)

    if what.startswith("testpdf"):
        if fmt != "docx":
            return redirect("/templates/?doc=%s&path=file&fmt=%s&msg=notest" % (kind, fmt))
        data = path.read_bytes() if path is not None and path.exists() else build_builtin_docx(kind)
        data = fill_docx(data, sample_header(kind), sample_items(kind))
        try:
            pdf = office_pdf.convert_to_pdf(data, ".docx")
        except office_pdf.PdfConversionError as exc:
            return HttpResponse(str(exc), status=503, content_type="text/plain; charset=utf-8")
        return inline_pdf_response(pdf, "试用填充_%s.pdf" % label)
    if what.startswith("test"):
        if fmt == "docx":
            data = path.read_bytes() if path is not None and path.exists() else build_builtin_docx(kind)
            data = fill_docx(data, sample_header(kind), sample_items(kind))
            return attachment_response(data, "试用填充_%s.docx" % label, DOCX_CONTENT_TYPE)
        return redirect("/templates/?doc=%s&path=file&fmt=%s&msg=notest" % (kind, fmt))
    if path is None or not path.exists():
        return redirect("/templates/?doc=%s&path=file&fmt=%s&msg=nofile" % (kind, fmt))
    content_type = DOCX_CONTENT_TYPE if fmt == "docx" else XLSX_CONTENT_TYPE
    name = ("%s.%s" % (tpl.name, fmt)) if tpl is not None else ("当前模板_%s.%s" % (label, fmt))
    return attachment_response(path.read_bytes(), name, content_type)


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
    return "table" if (value or "").strip() == "table" else "file"


def _fmt(value: str | None) -> str:
    return "docx" if (value or "").strip() == "docx" else "xlsx"


@role_required()
def template_page(request):
    if not is_editor(request.user):
        return redirect(reverse("docs_list") + "?denied=area")

    downloaded = _download(request)
    if downloaded is not None:
        return downloaded

    active_doc = _kind(request.GET.get("doc"))
    active_path = _path(request.GET.get("path"))
    active_fmt = _fmt(request.GET.get("fmt"))
    if active_doc == "docform" and active_path == "table":
        pass  # 审播单同样支持两条路径，无需特殊处理

    back = "/templates/?doc=%s&path=%s" % (active_doc, active_path)
    if active_path == "file":
        back += "&fmt=%s" % active_fmt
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
        elif action in ("xlsx_upload", "xlsx_delete", "file_upload", "file_delete",
                        "docx_upload", "docx_delete"):
            kind = _kind(request.POST.get("kind") or active_doc)
            fmt = _fmt("docx" if ("docx" in action or request.POST.get("fmt") == "docx") else "xlsx")
            prefix = "/templates/?doc=%s&path=file&fmt=%s" % (kind, fmt)
            if action.endswith("delete"):
                tpl_id = to_int(request.POST.get("id"), 0)
                if tpl_id > 0:
                    delete_output_template(tpl_id)
                else:
                    delete_template(kind, fmt)  # 兼容旧版固定路径文件
                return redirect(prefix + "&msg=filedel")
            upload = request.FILES.get("file")
            if upload is None:
                return redirect(prefix + "&msg=filenone")
            expected = "." + fmt
            if not upload.name.lower().endswith(expected):
                return redirect(prefix + "&msg=filetype")
            if upload.size > MAX_TEMPLATE_SIZE:
                return redirect(prefix + "&msg=filebig")
            upload.seek(0)
            data = upload.read()
            if fmt == "docx":
                try:
                    inspect_docx(data, kind)
                except DocxTemplateError:
                    return redirect(prefix + "&msg=filebad")
            else:
                try:
                    from openpyxl import load_workbook

                    load_workbook(BytesIO(data), read_only=True).close()
                except Exception:  # noqa: BLE001
                    return redirect(prefix + "&msg=filebad")
            name = _clip(request.POST.get("name"), 50) or Path(upload.name).stem[:50] or "模板"
            tpl = save_output_template(kind, fmt, name, data, upload.name)
            if request.POST.get("is_default") == "1":
                set_default_output_template(kind, fmt, tpl.id)
            return redirect(prefix + "&msg=fileok")
        elif action == "file_default":
            kind = _kind(request.POST.get("kind") or active_doc)
            fmt = _fmt(request.POST.get("fmt"))
            tpl_id = to_int(request.POST.get("id"), 0)
            msg = "defaultok" if set_default_output_template(kind, fmt, tpl_id) else "nofile"
            return redirect("/templates/?doc=%s&path=file&fmt=%s&msg=%s" % (kind, fmt, msg))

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
        "fileok": "模板已上传。同格式可保存多套，设为默认的那套用于下载与 PDF。",
        "filedel": "模板已删除，生效模板自动切换到默认或最早一套。",
        "filenone": "请选择要上传的模板文件。",
        "filetype": "文件扩展名与所选格式不一致。",
        "filebig": "模板文件超过 8MB 上限。",
        "filebad": "文件不是有效的模板（DOCX / XLSX 结构损坏）。",
        "notest": "试用填充仅支持 Word 模板；Excel 模板可直接下载后查看。",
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

    docx_check = _docx_check(active_doc)
    file_check = docx_check if active_fmt == "docx" else _xlsx_check(active_doc)
    return render(
        request,
        "templates/index.html",
        {
            "message": message,
            "active_doc": active_doc,
            "active_path": active_path,
            "active_fmt": active_fmt,
            "active_label": XLSX_LABELS[active_doc],
            "pdf_available": office_pdf.available(),
            "rundown_tpls": rundown_tpls,
            "docform_tpls": docform_tpls,
            "columns": list(RundownCol.objects.order_by("sortno", "id")[:100]),
            "col_keys": [{"key": key, "label": COL_LABELS[key]} for key in COL_KEYS],
            "scopes": SCOPES,
            "editing": editing,
            "default_rowdef": DEFAULT_ROWDEF,
            "file": _file_info(active_doc, active_fmt),
            "output_tpls": _tpl_rows(active_doc, active_fmt),
            "legacy_exists": template_path(active_doc, active_fmt).exists(),
            "docx": _file_info(active_doc, "docx"),
            "xlsx": _file_info(active_doc, "xlsx"),
            "field_rows": [
                {
                    "scope": "单头" if field.scope == "head" else "条目行",
                    "token": "{" + field.key + "}",
                    "label": field.label,
                    "sample": field.sample,
                }
                for field in template_fields(active_doc)
            ],
            "docx_check": docx_check,
            "file_check": file_check,
            "default_id": get_default_id(active_doc),
            "col_names": [col.name for col in RundownCol.objects.order_by("sortno", "id")[:200]],
            "rowdef_keys": ["title", "reporter", "gjdata", "doctype", "tags",
                            "status", "docid", "content", "blank"],
        },
    )
