"""模板工作台：表单类型列表、类型详情与令牌手册。

信息架构：

    /templates/                表单类型列表
    /templates/type/<code>/    类型详情（files / tokens / settings）
    /templates/tokens/         令牌手册 + 全局静态令牌
    /templates/columns/        栏目字典与模板方案映射

旧 URL（``?doc=<code>``、``?new_type=1``）保持兼容渲染，
所有 ``?download=...`` 仍由 ``/templates/`` 处理。
"""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from core import office_pdf, rd_templates, syslog
from core.common import to_int
from core.decorators import require_perm
from core.forms import (
    ColumnAddForm,
    ColumnSaveForm,
    FormTypeForm,
    IdForm,
    StaticTokenForm,
    TemplateFileForm,
)
from core.formtypes import (
    DEFAULT_TEXT_HEAD,
    DEFAULT_TEXT_ITEM,
    DEFAULT_TITLE_PREFIX,
    SOURCES,
    all_types,
    formats_for_source,
    source_label,
    source_of,
    supports_xlsx,
    type_by_code,
)
from core.http_utils import (
    DOCX_CONTENT_TYPE,
    ODS_CONTENT_TYPE,
    ODT_CONTENT_TYPE,
    XLSX_CONTENT_TYPE,
    attachment_response,
    inline_pdf_response,
)
from core import columns as column_service
from core.models import FormType, OutputTpl, Rundown, RundownCol, StaticToken
from core.output.contracts import (
    alias_tokens,
    applicable_fields,
    catalog,
    sample_body,
    sample_header,
    sample_items,
    static_token_rows,
)
from core.output.docx import DocxTemplateError, build_builtin_docx, inspect_docx
from core.output.pipeline import render_docx
from core.output.typography import apply_print_styles
from core.output.sources import Source
from core.output.templates import (
    FORMAT_HINTS,
    FORMAT_LABELS,
    MAX_TEMPLATE_SIZE,
    ODF_FORMATS,
    RESERVE_KEEP,
    RESERVE_POLICIES,
    UPLOAD_SUFFIXES,
    delete_output_template,
    delete_template,
    norm_reserve_policy,
    output_templates,
    output_tpl_path,
    output_tpl_source_path,
    resolve_template_info,
    save_output_template,
    set_default_output_template,
    template_info,
    template_path,
    update_output_template_policy,
)
from core.output.xlsx import XlsxTemplateError, inspect_xlsx

_FORM_TYPE_FIELD_LABELS = {
    "name": "名称",
    "icon": "图标",
    "sortno": "排序",
    "enabled": "启用状态",
    "remark": "备注",
    "title_prefix": "标题前缀",
    "text_head": "文本头部",
    "text_item": "文本条目",
}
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
TAB_KEYS = ("files", "tokens", "settings")

MESSAGES = {
    "typeok": "表单类型已保存。",
    "typedel": "表单类型已删除。",
    "typebusy": "该表单类型下还有模板，请先在模板列表中删除它们。",
    "typeref": "该模板方案仍被栏目或串联单引用，请先解除关联。",
    "typecode": "类型编码需为小写字母/数字/短横线，且以字母开头（不超过 20 字符）。",
    "typcdup": "类型编码已被占用。",
    "colsaved": "栏目已登记。",
    "colsave": "栏目模板方案已保存。",
    "coldup": "栏目名称已存在。",
    "coldeleted": "栏目已删除。",
    "coldisabled": "栏目已被引用，已改为停用（保留历史单据/稿件展示，不再作为新选项）。",
    "colenabled": "栏目已启用。",
    "fileok": "模板已上传。同格式可保存多套，下载与 PDF 使用设为默认的一套。",
    "filedel": "模板已删除，生效模板自动切换到默认或最早一套。",
    "filenone": "请选择要上传的模板文件。",
    "filetype": "文件类型与所选格式不一致：文字文档支持 DOCX/ODT，表格支持 XLSX/ODS。",
    "filebig": "模板文件超过 8MB 上限。",
    "filebad": "文件不是有效的模板（DOCX/XLSX/ODT/ODS 结构损坏或无法转换）。",
    "fileconv": "开放文档格式需要服务器安装 LibreOffice；也可另存为 DOCX/XLSX 后上传。",
    "notest": "试用填充仅支持文字文档；表格模板可下载后查看。",
    "nofile": "当前未上传模板，可先下载内置模板作为起点。",
    "defaultok": "已设为默认模板；打印或导出未指定模板时使用该模板。",
    "policyok": "预留行策略已保存，仅对本套模板生效。",
    "styleok": "已生成标准样式副本；请先试用 PDF，确认后再设为默认。",
    "stylebody": "模板中没有可应用的正文顶层 {body}，无法写入稿件稿纸样式。",
    "stylebad": "模板样式写入失败，请确认文件是有效的 DOCX。",
    "styleonly": "标准稿纸样式仅适用于「稿件」类型的 DOCX 模板。",
    "tokenok": "静态令牌已保存。",
    "tokendel": "静态令牌已删除。",
    "tokenkey": "令牌键需为小写字母开头，只含小写字母/数字/下划线，不超过 30 字符。",
    "tokendup": "该令牌键已被占用。",
    "tokenscope": "该令牌键属于系统内置或条目令牌，不可自定义。",
    "tokenbrace": "令牌值不可包含 { 或 }，以免填充时被再次解析。",
}


def _url(base: str, **params) -> str:
    data = {key: value for key, value in params.items() if value is not None}
    if not data:
        return base
    return base + ("&" if "?" in base else "?") + urlencode(data)


def _msg_text(request) -> str:
    return MESSAGES.get((request.GET.get("msg") or "").strip(), "")


def _code(value: str | None) -> str:
    return ((value or "").strip()[:20] or "rundown")


def _fmt(value: str | None) -> str:
    return "xlsx" if (value or "").strip() == "xlsx" else "docx"


def _normalize_fmt(fmt: str, source: str) -> str:
    return fmt if fmt in formats_for_source(source) else "docx"


def _type_or_default(value: str | None):
    item = type_by_code(value)
    if item is not None:
        return item
    types = all_types()
    enabled = [row for row in types if row.enabled]
    return (enabled or types or [None])[0]


def _field_scope(scope: str) -> str:
    return {"head": "单头", "body": "正文", "item": "条目行"}.get(scope, "条目行")


def _field_rows(source: str) -> list[dict]:
    rows = [
        {
            "token": "{" + field.key + "}",
            "label": field.label,
            "sample": field.sample,
            "scope": _field_scope(field.scope),
        }
        for field in applicable_fields(source)
    ]
    rows.extend({
        "token": "{" + row["key"] + "}",
        "label": row.get("label") or row["key"],
        "sample": row.get("value") or "",
        "scope": "全局",
    } for row in static_token_rows() if row.get("enabled"))
    return rows


def _applies_label(codes) -> str:
    if "*" in codes:
        return "全部表单类型"
    return "、".join(SOURCES.get(code, code) for code in codes)


def _token_groups(source: str | None = None) -> list[dict]:
    groups = []
    for group in catalog():
        if source and source not in group["applies_to"]:
            continue
        groups.append({
            "key": group["key"],
            "label": group["label"],
            "applies_to": group["applies_to"],
            "applies_label": _applies_label(group["applies_to"]),
            "fields": [
                {
                    "token": "{" + field.key + "}",
                    "label": field.label,
                    "sample": field.sample,
                    "scope": _field_scope(field.scope),
                }
                for field in group["fields"]
            ],
        })
    if source:
        aliases = alias_tokens(source)
        if aliases:
            groups.append({
                "key": "aliases", "label": "兼容别名", "applies_to": (source,),
                "applies_label": _applies_label((source,)),
                "fields": [
                    {"token": row["token"], "label": "等价于 " + row["target"],
                     "sample": row["target"], "scope": "单头"}
                    for row in aliases
                ],
            })
    groups.append({
        "key": "static", "label": "静态令牌", "applies_to": ("*",),
        "applies_label": _applies_label(("*",)),
        "fields": [
            {
                "token": "{" + row["key"] + "}",
                "label": row.get("label") or row["key"],
                "sample": row.get("value") or "",
                "scope": "全局",
            }
            for row in static_token_rows()
        ],
    })
    return groups


def _token_group_tabs(groups: list[dict], base: str, group_key: str = ""):
    """给令牌分组生成卡片内页签：每项带 url 与 active 标记。"""
    active_key = group_key if any(group["key"] == group_key for group in groups) else (
        groups[0]["key"] if groups else "")
    tabs = [
        {**group, "active": group["key"] == active_key, "url": _url(base, group=group["key"])}
        for group in groups
    ]
    return tabs, next((row for row in tabs if row["active"]), None)


def _file_info(kind: str, fmt: str) -> dict:
    info = template_info(kind, fmt)
    info["fmt"] = fmt
    info["fmt_label"] = FORMAT_LABELS[fmt]
    return info


def _tpl_rows(kind: str, fmt: str) -> list[dict]:
    rows = []
    for tpl in output_templates(kind, fmt):
        size, mtime, missing = 0, "", True
        path = output_tpl_path(tpl)
        if path is not None:
            stat = path.stat()
            size = round(stat.st_size / 1024, 1)
            mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            missing = False
        source_suffix = (
            Path(tpl.source_file.name).suffix.lower().lstrip(".")
            if tpl.source_file else ""
        )
        rows.append({
            "id": tpl.id,
            "name": tpl.name or "",
            "default": tpl.is_default,
            "size": size,
            "time": mtime,
            "missing": missing,
            "source_suffix": source_suffix.upper(),
            "reserve_policy": norm_reserve_policy(tpl.reserve_policy),
            "reserve_label": RESERVE_POLICIES[norm_reserve_policy(tpl.reserve_policy)],
        })
    return rows


def _docx_check(kind: str, source: str) -> dict:
    path = resolve_template_info(kind, "docx")[0]
    if path is None:
        return {"exists": False}
    try:
        result = inspect_docx(path.read_bytes(), source)
    except DocxTemplateError:
        return {"exists": True, "error": "当前文档模板无法读取"}
    result["exists"] = True
    typography = result.get("typography") or {}
    result["warn"] = bool(
        result.get("unknown")
        or (source == "doc" and not result.get("has_body"))
        or (source != "doc" and not result.get("has_item"))
        or (source == "doc" and typography.get("body_found")
            and typography.get("mode") != "template")
    )
    return result


def _xlsx_check(kind: str, source: str) -> dict:
    path = resolve_template_info(kind, "xlsx")[0]
    if path is None:
        return {"exists": False}
    try:
        result = inspect_xlsx(path.read_bytes(), source)
    except XlsxTemplateError:
        return {"exists": True, "error": "当前表格模板无法读取"}
    result["exists"] = True
    result["warn"] = bool(
        result.get("unknown")
        or (source == "doc" and not result.get("has_body"))
        or (source != "doc" and not result.get("has_item"))
    )
    return result


def build_builtin_xlsx(source: str) -> bytes:
    """生成「带令牌的空模板」，供用户下载后调整样式与字段。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side

    wb = Workbook()
    ws = wb.active
    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    if source == "rundown":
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
    for index in range(1, len(headers) + 1):
        ws.cell(row=start_row + 1, column=index, value="").border = border

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _download(request, default_kind: str | None = None, default_fmt: str | None = None):
    """只读下载：指定模板 / 当前生效模板 / 内置模板 / 试用填充。"""
    what = (request.GET.get("download") or "").strip()
    if not what:
        return None

    tpl = None
    if what.startswith(("tpl-", "test-tpl-", "testpdf-tpl-")):
        tpl = OutputTpl.objects.filter(pk=to_int(what.rsplit("-", 1)[-1], 0)).first()
        if tpl is None:
            return redirect(_url(reverse("templates"), msg="nofile"))
        kind, fmt = tpl.kind, tpl.fmt
        info = type_by_code(kind)
        label = info.name if info is not None else "模板"
        source = info.source if info is not None else source_of(kind)
    else:
        kind = default_kind or _code(request.GET.get("doc"))
        info = type_by_code(kind)
        source = info.source if info is not None else source_of(kind)
        label = info.name if info is not None else "模板"
        fmt = _normalize_fmt(default_fmt or _fmt(request.GET.get("fmt")), source)

    out_fmt = (request.GET.get("out") or "").strip().lower()

    def _deliver(data: bytes, name: str, default_fmt: str):
        """按 `out=odt/ods` 交付开放文档；未指定或同族时保持原格式。"""
        target = out_fmt if out_fmt in ("odt", "ods") else ""
        if target and target != default_fmt:
            try:
                data = office_pdf.convert_format(data, "." + default_fmt, target)
            except office_pdf.PdfConversionError as exc:
                return HttpResponse(str(exc), status=503,
                                    content_type="text/plain; charset=utf-8")
            name = name.rsplit(".", 1)[0] + "." + target
            content_type = ODT_CONTENT_TYPE if target == "odt" else ODS_CONTENT_TYPE
        else:
            content_type = DOCX_CONTENT_TYPE if default_fmt == "docx" else XLSX_CONTENT_TYPE
        return attachment_response(data, name, content_type)

    if what.startswith("builtin"):
        if fmt == "docx":
            return _deliver(build_builtin_docx(source), "内置模板_%s.docx" % label, "docx")
        if not supports_xlsx(source):
            return redirect(_url(reverse("templates"), doc=kind, fmt="docx", msg="notest"))
        return _deliver(build_builtin_xlsx(source), "内置模板_%s.xlsx" % label, "xlsx")

    if tpl is not None:
        path = output_tpl_path(tpl)
        reserve_policy = norm_reserve_policy(tpl.reserve_policy)
    else:
        # 工作台以「当前表单类型」为准；按数据源汇总只发生在打印/导出侧。
        path, reserve_policy = resolve_template_info(kind, fmt)

    if what.startswith("testpdf"):
        if fmt != "docx":
            return redirect(_url(reverse("templates"), doc=kind, fmt=fmt, msg="notest"))
        data = path.read_bytes() if path is not None and path.exists() else build_builtin_docx(source)
        data = render_docx(
            Source(source, sample_header(source), sample_items(source), sample_body(source)),
            data, reserve_policy)
        try:
            pdf = office_pdf.convert_to_pdf(data, ".docx")
        except office_pdf.PdfConversionError as exc:
            return HttpResponse(str(exc), status=503, content_type="text/plain; charset=utf-8")
        return inline_pdf_response(pdf, "试用填充_%s.pdf" % label)
    if what.startswith("test"):
        if fmt == "docx":
            data = path.read_bytes() if path is not None and path.exists() else build_builtin_docx(source)
            data = render_docx(
                Source(source, sample_header(source), sample_items(source), sample_body(source)),
                data, reserve_policy)
            return attachment_response(data, "试用填充_%s.docx" % label, DOCX_CONTENT_TYPE)
        return redirect(_url(reverse("templates"), doc=kind, fmt=fmt, msg="notest"))
    if path is None or not path.exists():
        return redirect(_url(reverse("templates"), doc=kind, fmt=fmt, msg="nofile"))
    current_tpl = tpl if tpl is not None else output_templates(kind, fmt).first()
    source_path = output_tpl_source_path(current_tpl)
    requested = out_fmt if out_fmt in ("docx", "xlsx", "odt", "ods") else ""
    if source_path is not None:
        source_suffix = source_path.suffix.lower().lstrip(".")
        # 默认下载与「下载原始 ODF」都直接返回上传时的原文件，避免往返转换；
        # 显式 out=docx/xlsx 时仍返回工作副本。
        if not requested or requested == source_suffix:
            base = tpl.name if tpl is not None else "当前模板_%s" % label
            content_type = {
                "docx": DOCX_CONTENT_TYPE, "xlsx": XLSX_CONTENT_TYPE,
                "odt": ODT_CONTENT_TYPE, "ods": ODS_CONTENT_TYPE,
            }.get(source_suffix)
            if content_type:
                return attachment_response(
                    source_path.read_bytes(), "%s.%s" % (base, source_suffix), content_type)
    name = ("%s.%s" % (tpl.name, fmt)) if tpl is not None else ("当前模板_%s.%s" % (label, fmt))
    return _deliver(path.read_bytes(), name, fmt)


def _form_type_rows() -> list[dict]:
    stats: dict[tuple[str, str], int] = {}
    defaults: dict[tuple[str, str], str] = {}
    for row in OutputTpl.objects.values("kind", "fmt", "is_default", "name").order_by(
            "kind", "fmt", "-is_default", "id"):
        key = (row["kind"], row["fmt"])
        stats[key] = stats.get(key, 0) + 1
        if key not in defaults:
            defaults[key] = row["name"] or ""
    form_types = []
    for row in all_types():
        docx_count = stats.get((row.code, "docx"), 0)
        xlsx_count = stats.get((row.code, "xlsx"), 0)
        form_types.append({
            "id": getattr(row, "id", 0),
            "code": row.code,
            "name": row.name,
            "source": row.source,
            "source_label": source_label(row.source),
            "icon": row.icon,
            "sortno": row.sortno,
            "enabled": row.enabled,
            "remark": row.remark,
            "title_prefix": getattr(row, "title_prefix", DEFAULT_TITLE_PREFIX),
            "text_head": getattr(row, "text_head", DEFAULT_TEXT_HEAD),
            "text_item": getattr(row, "text_item", DEFAULT_TEXT_ITEM),
            "count": docx_count + xlsx_count,
            "docx_count": docx_count,
            "xlsx_count": xlsx_count,
            "docx_default": defaults.get((row.code, "docx"), ""),
            "xlsx_default": defaults.get((row.code, "xlsx"), ""),
            "formats": [FORMAT_LABELS[fmt] for fmt in formats_for_source(row.source)],
            "supports_xlsx": supports_xlsx(row.source),
        })
    return form_types


def _type_editing(open_editor: bool = False) -> dict:
    """新建表单类型的对话框初值；类型编辑在详情页「类型设置」。"""
    return {
        "open": open_editor,
        "id": 0,
        "code": "",
        "name": "",
        "source": "rundown",
        "icon": "bi-file-earmark-text",
        "sortno": 0,
        "enabled": True,
        "remark": "",
        "title_prefix": DEFAULT_TITLE_PREFIX,
        "text_head": DEFAULT_TEXT_HEAD,
        "text_item": DEFAULT_TEXT_ITEM,
    }


def _base_context(request) -> dict:
    return {
        "message": _msg_text(request),
        "form_types": _form_type_rows(),
        "sources": [{"code": code, "label": label} for code, label in SOURCES.items()],
        "columns": list(RundownCol.objects.order_by("sortno", "id")[:100]),
        "col_keys": [{"key": key, "label": COL_LABELS[key]} for key in COL_KEYS],
        "col_names": [col.name for col in RundownCol.objects.order_by("sortno", "id")[:200]],
    }


def _detail_context(request, active_type, tab: str, message: str = "") -> dict:
    active_doc = active_type.code
    active_source = active_type.source
    active_label = active_type.name
    active_fmt = _normalize_fmt(_fmt(request.GET.get("fmt")), active_source)
    active_info = next((row for row in _form_type_rows() if row["code"] == active_doc), None)
    docx_check = _docx_check(active_doc, active_source)
    file_check = docx_check if active_fmt == "docx" else _xlsx_check(active_doc, active_source)
    base = _base_context(request)
    back = reverse("templates_type", args=[active_doc])
    token_tabs, active_token_group = _token_group_tabs(
        _token_groups(active_source),
        _url(back, fmt=active_fmt, tab="tokens"),
        (request.GET.get("group") or "").strip(),
    )
    return {
        **base,
        "message": message or base["message"],
        "active_doc": active_doc,
        "active_type": active_info,
        "active_source": active_source,
        "active_label": active_label,
        "active_path": "file",
        "active_fmt": active_fmt,
        "format_label": FORMAT_LABELS[active_fmt],
        "format_hint": FORMAT_HINTS[active_fmt],
        "odf_format": ODF_FORMATS[active_fmt],
        "upload_accept": ",".join(UPLOAD_SUFFIXES[active_fmt]),
        "tab": tab if tab in TAB_KEYS else "files",
        "is_doc": active_source == "doc",
        "supports_xlsx": supports_xlsx(active_source),
        "pdf_available": office_pdf.available(),
        "file": _file_info(active_doc, active_fmt),
        "output_tpls": _tpl_rows(active_doc, active_fmt),
        "reserve_policies": [
            {"value": value, "label": label}
            for value, label in RESERVE_POLICIES.items()
        ],
        "reserve_keep": RESERVE_KEEP,
        "legacy_exists": template_path(active_doc, active_fmt).exists(),
        "docx": _file_info(active_doc, "docx"),
        "xlsx": _file_info(active_doc, "xlsx"),
        "field_rows": _field_rows(active_source),
        "token_groups": token_tabs,
        "active_token_group": active_token_group,
        "static_tokens": static_token_rows(),
        "docx_check": docx_check,
        "file_check": file_check,
        "post_url": back,
        "list_url": reverse("templates"),
        "tokens_url": reverse("templates_tokens"),
        "files_tab_url": _url(back, fmt=active_fmt, tab="files"),
        "tokens_tab_url": _url(back, fmt=active_fmt, tab="tokens"),
        "settings_tab_url": _url(back, fmt=active_fmt, tab="settings"),
        "download_base": _url(reverse("templates"), doc=active_doc, fmt=active_fmt),
    }


def _render_list(request, message: str = "", open_editor: bool = False):
    context = {
        **_base_context(request),
        "message": message or _msg_text(request),
        "type_editing": _type_editing(open_editor=open_editor),
        "list_url": reverse("templates"),
        "post_url": reverse("templates"),
        "tokens_url": reverse("templates_tokens"),
    }
    return render(request, "templates/list.html", context)


def _handle_actions(request, active_type, active_doc: str, active_fmt: str,
                    back: str, lock_kind: bool = False):
    """集中处理类型、模板、栏目动作；返回响应或 None。"""
    action = (request.POST.get("action") or "").strip()

    if action == "formtype_save":
        form = FormTypeForm(request.POST)
        if not form.is_valid():
            code = form.first_error_code
            if code in ("code", "dup"):
                msg = "typcdup" if code == "dup" else "typecode"
                return redirect(_url(reverse("templates"), new_type=1, msg=msg))
            return redirect(_url(back, msg="typecode"))
        data = form.cleaned_data
        row = form.row
        if row is None:
            with transaction.atomic():
                row = FormType.objects.create(
                    code=data["code"],
                    name=data["name"],
                    source=data["source"],
                    icon=data["icon"],
                    sortno=data["sortno"],
                    enabled=data["enabled"],
                    remark=data["remark"],
                    title_prefix=data["title_prefix"],
                    text_head=data["text_head"],
                    text_item=data["text_item"],
                )
                syslog.log_event(
                    actor=request.user, category="resource",
                    action="resource.formtype.create",
                    summary="新增表单类型「%s」" % data["name"],
                    target_type="form_type", target_id=row.id,
                    target_label=data["name"],
                    detail={
                        "code": data["code"],
                        "source": data["source"],
                        "enabled": data["enabled"],
                    },
                )
            return redirect(_url(reverse("templates"), doc=row.code, msg="typeok"))
        before = {
            field: getattr(row, field)
            for field in _FORM_TYPE_FIELD_LABELS
        }
        row.name = data["name"]
        row.icon = data["icon"]
        row.sortno = data["sortno"]
        row.enabled = data["enabled"]
        row.remark = data["remark"]
        row.title_prefix = data["title_prefix"]
        row.text_head = data["text_head"]
        row.text_item = data["text_item"]
        changes = [
            label for field, label in _FORM_TYPE_FIELD_LABELS.items()
            if before[field] != getattr(row, field)
        ]
        with transaction.atomic():
            row.save(update_fields=[
                "name", "icon", "sortno", "enabled", "remark",
                "title_prefix", "text_head", "text_item"])
            if changes:
                syslog.log_event(
                    actor=request.user, category="resource",
                    action="resource.formtype.update",
                    summary="编辑表单类型「%s」：%s" % (
                        row.name, "、".join(changes)
                    ),
                    target_type="form_type", target_id=row.id,
                    target_label=row.name,
                    detail={"code": row.code, "changed_fields": changes},
                )
        return redirect(_url(back, msg="typeok"))

    if action == "formtype_delete":
        form = IdForm(request.POST)
        form.is_valid()
        row = FormType.objects.filter(pk=form.cleaned_data["id"]).first()
        if row is not None:
            if OutputTpl.objects.filter(kind=row.code).exists():
                return redirect(_url(back, msg="typebusy"))
            if (RundownCol.objects.filter(template_code=row.code).exists()
                    or Rundown.objects.filter(template_code=row.code).exists()):
                return redirect(_url(back, msg="typeref"))
            was_active = row.code == active_doc
            row_id, row_code, row_name = row.id, row.code, row.name
            with transaction.atomic():
                row.delete()
                syslog.log_event(
                    actor=request.user, category="resource",
                    action="resource.formtype.delete",
                    summary="删除表单类型「%s」" % row_name,
                    target_type="form_type", target_id=row_id,
                    target_label=row_name,
                    detail={"code": row_code},
                )
            if was_active:
                return redirect(_url(reverse("templates"), msg="typedel"))
        return redirect(_url(back, msg="typedel"))

    if action == "col_add":
        form = ColumnAddForm(request.POST)
        form.is_valid()
        name = form.cleaned_data["name"]
        code = form.cleaned_data["template_code"]
        if name:
            existing = RundownCol.objects.filter(name=name).first()
            old_code = existing.template_code if existing else ""
            row, created = column_service.ensure_column(name, template_code=code)
            if created:
                syslog.log_event(
                    actor=request.user, category="resource",
                    action="resource.column.create",
                    summary="新增栏目「%s」" % name,
                    target_type="rundown_col", target_id=row.id,
                    target_label=name,
                    detail={"template_code": code},
                )
            elif existing is not None and old_code != code:
                syslog.log_event(
                    actor=request.user, category="resource",
                    action="resource.column.update",
                    summary="调整栏目「%s」模板方案：%s → %s" % (
                        name, old_code or "未指定", code or "未指定"
                    ),
                    target_type="rundown_col", target_id=row.id,
                    target_label=name,
                    detail={"before": old_code, "after": code},
                )
        return redirect(_url(back, msg="colsaved"))

    if action == "col_delete":
        form = IdForm(request.POST)
        form.is_valid()
        col_id = form.cleaned_data["id"]
        if col_id > 0:
            col = RundownCol.objects.filter(pk=col_id).first()
            if col is not None:
                col_name = col.name
                with transaction.atomic():
                    column_service.delete_column(col)
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.column.delete",
                        summary="删除栏目「%s」" % col_name,
                        target_type="rundown_col", target_id=col_id,
                        target_label=col_name,
                    )
        return redirect(_url(back, msg="coldeleted"))

    if action == "file_style":
        form = TemplateFileForm(request.POST)
        form.is_valid()
        data = form.cleaned_data
        row = active_type if lock_kind and active_type is not None else _type_or_default(
            data["kind"] or active_doc)
        if row is None or row.source != "doc":
            return redirect(_url(back, msg="styleonly"))
        tpl_id = data["id"]
        tpl = OutputTpl.objects.filter(pk=tpl_id, kind=row.code, fmt="docx").first()
        path = output_tpl_path(tpl)
        if path is None:
            return redirect(_url(back, msg="nofile"))
        try:
            payload = apply_print_styles(path.read_bytes())
        except ValueError:
            return redirect(_url(back, fmt="docx", msg="stylebody"))
        except Exception:  # noqa: BLE001 —— 模板损坏时给出可读提示，不 500
            return redirect(_url(back, fmt="docx", msg="stylebad"))
        name = (tpl.name or "模板").strip()[:50]
        if not name.endswith("标准样式"):
            name = (name + " · 标准样式")[:50]
        with transaction.atomic():
            created_tpl = save_output_template(
                row.code, "docx", name, payload, "style-%d.docx" % tpl.id,
                reserve_policy=norm_reserve_policy(tpl.reserve_policy))
            syslog.log_event(
                actor=request.user, category="resource",
                action="resource.template.style",
                summary="生成标准样式副本：类型「%s」的模板「%s」" % (
                    row.name, name
                ),
                target_type="output_tpl",
                target_id=getattr(created_tpl, "id", None),
                target_label=name,
                detail={"kind": row.code, "fmt": "docx", "source_tpl": tpl.id},
            )
        return redirect(_url(back, fmt="docx", msg="styleok"))

    if action in ("xlsx_upload", "xlsx_delete", "file_upload", "file_delete",
                  "docx_upload", "docx_delete"):
        form = TemplateFileForm(request.POST)
        form.is_valid()
        data = form.cleaned_data
        if lock_kind and active_type is not None:
            row = active_type
        else:
            row = _type_or_default(data["kind"] or active_doc)
        if row is None:
            return redirect(_url(reverse("templates"), msg="typebusy"))
        kind, source = row.code, row.source
        fmt = _normalize_fmt(
            "docx" if ("docx" in action or data["fmt"] == "docx") else "xlsx",
            source,
        )
        if action.endswith("delete"):
            tpl_id = data["id"]
            with transaction.atomic():
                if tpl_id > 0:
                    old_tpl = OutputTpl.objects.filter(pk=tpl_id).first()
                    delete_output_template(tpl_id)
                    if old_tpl is not None:
                        syslog.log_event(
                            actor=request.user, category="resource",
                            action="resource.template.delete",
                            summary="删除文件模板「%s」（类型「%s」· %s）" % (
                                old_tpl.name, row.name, old_tpl.fmt.upper()
                            ),
                            target_type="output_tpl", target_id=tpl_id,
                            target_label=old_tpl.name,
                            detail={"kind": old_tpl.kind, "fmt": old_tpl.fmt},
                        )
                else:
                    delete_template(kind, fmt)
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.template.delete",
                        summary="删除文件模板：类型「%s」（%s）" % (
                            row.name, fmt.upper()
                        ),
                        target_type="output_tpl", target_label=row.name,
                        detail={"kind": kind, "fmt": fmt},
                    )
            return redirect(_url(back, fmt=fmt, msg="filedel"))
        upload = request.FILES.get("file")
        if upload is None:
            return redirect(_url(back, fmt=fmt, msg="filenone"))
        suffix = Path(upload.name).suffix.lower()
        if suffix not in UPLOAD_SUFFIXES[fmt]:
            return redirect(_url(back, fmt=fmt, msg="filetype"))
        if upload.size > MAX_TEMPLATE_SIZE:
            return redirect(_url(back, fmt=fmt, msg="filebig"))
        upload.seek(0)
        upload_data = upload.read()
        source_data = None
        source_filename = ""
        # ODT/ODS 先由 LibreOffice 转成内部格式，再走既有的令牌识别与填充；
        # 原始文件同时留存，下载模板时可直接返回，避免往返转换。
        if suffix != "." + fmt:
            source_data, source_filename = upload_data, upload.name
            try:
                upload_data = office_pdf.convert_format(upload_data, suffix, fmt)
            except office_pdf.PdfConversionError:
                return redirect(_url(back, fmt=fmt, msg="fileconv"))
        try:
            if fmt == "docx":
                inspect_docx(upload_data, source)
            else:
                inspect_xlsx(upload_data, source)
        except (DocxTemplateError, XlsxTemplateError):
            return redirect(_url(back, fmt=fmt, msg="filebad"))
        name = data["name"] or Path(upload.name).stem[:50] or "模板"
        filename = Path(upload.name).stem + "." + fmt
        with transaction.atomic():
            tpl = save_output_template(
                kind, fmt, name, upload_data, filename,
                reserve_policy=data["reserve_policy"],
                source_data=source_data, source_filename=source_filename,
            )
            if data["is_default"]:
                set_default_output_template(kind, fmt, tpl.id)
            syslog.log_event(
                actor=request.user, category="resource",
                action="resource.template.upload",
                summary="上传文件模板「%s」（类型「%s」· %s）" % (
                    name, row.name, fmt.upper()
                ),
                target_type="output_tpl", target_id=tpl.id,
                target_label=name,
                detail={
                    "kind": kind,
                    "fmt": fmt,
                    "is_default": bool(data["is_default"]),
                    "reserve_policy": data["reserve_policy"],
                },
            )
        return redirect(_url(back, fmt=fmt, msg="fileok"))

    if action == "file_policy":
        form = TemplateFileForm(request.POST)
        form.is_valid()
        data = form.cleaned_data
        row = active_type if lock_kind and active_type is not None else _type_or_default(
            data["kind"] or active_doc)
        if row is None:
            return redirect(_url(reverse("templates"), msg="typebusy"))
        fmt = _normalize_fmt(_fmt(data["fmt"]), row.source)
        old_tpl = OutputTpl.objects.filter(pk=data["id"]).first()
        with transaction.atomic():
            ok = update_output_template_policy(data["id"], data["reserve_policy"])
            if ok and old_tpl is not None:
                new_policy = norm_reserve_policy(data["reserve_policy"])
                if old_tpl.reserve_policy != new_policy:
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.template.policy",
                        summary="调整模板「%s」预留行策略：%s → %s" % (
                            old_tpl.name,
                            RESERVE_POLICIES.get(
                                old_tpl.reserve_policy, old_tpl.reserve_policy
                            ),
                            RESERVE_POLICIES.get(new_policy, new_policy),
                        ),
                        target_type="output_tpl", target_id=old_tpl.id,
                        target_label=old_tpl.name,
                        detail={
                            "kind": old_tpl.kind,
                            "fmt": old_tpl.fmt,
                            "before": old_tpl.reserve_policy,
                            "after": new_policy,
                        },
                    )
        return redirect(_url(back, fmt=fmt, msg="policyok" if ok else "nofile"))

    if action == "file_default":
        form = TemplateFileForm(request.POST)
        form.is_valid()
        data = form.cleaned_data
        row = active_type if lock_kind and active_type is not None else _type_or_default(
            data["kind"] or active_doc)
        if row is None:
            return redirect(_url(reverse("templates"), msg="typebusy"))
        fmt = _normalize_fmt(_fmt(data["fmt"]), row.source)
        old_tpl = OutputTpl.objects.filter(pk=data["id"]).first()
        was_default = bool(old_tpl and old_tpl.is_default)
        with transaction.atomic():
            ok = set_default_output_template(row.code, fmt, data["id"])
            if ok and old_tpl is not None and not was_default:
                syslog.log_event(
                    actor=request.user, category="resource",
                    action="resource.template.default",
                    summary="设为默认文件模板：「%s」（类型「%s」· %s）" % (
                        old_tpl.name, row.name, fmt.upper()
                    ),
                    target_type="output_tpl", target_id=old_tpl.id,
                    target_label=old_tpl.name,
                    detail={"kind": row.code, "fmt": fmt},
                )
        return redirect(_url(back, fmt=fmt, msg="defaultok" if ok else "nofile"))

    return None


def _handle_static_actions(request):
    action = (request.POST.get("action") or "").strip()
    if action == "static_token_save":
        form = StaticTokenForm(request.POST)
        if not form.is_valid():
            return redirect(_url(
                reverse("templates_tokens"), msg=form.first_error_code,
                edit=form.token_id or None))
        data = form.cleaned_data
        key = data["key"]
        row = StaticToken.objects.filter(pk=form.token_id).first()
        creating = row is None
        if row is None:
            row = StaticToken(key=key)
        before = {
            "key": row.key,
            "label": row.label,
            "value": row.value,
            "enabled": row.enabled,
            "sortno": row.sortno,
        }
        row.key = key
        row.label = data["label"] or key
        row.value = data["value"]
        row.enabled = data["enabled"]
        row.sortno = data["sortno"]
        try:
            with transaction.atomic():
                row.save()
                if creating:
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.static_token.create",
                        summary="新增静态令牌「%s」（%s）" % (row.label, row.key),
                        target_type="static_token", target_id=row.id,
                        target_label=row.label,
                        detail={
                            "key": row.key,
                            "enabled": row.enabled,
                            "sortno": row.sortno,
                        },
                    )
                else:
                    changes = []
                    if before["key"] != row.key:
                        changes.append("令牌键 %s → %s" % (before["key"], row.key))
                    if before["label"] != row.label:
                        changes.append("名称「%s」→「%s」" % (before["label"], row.label))
                    if before["value"] != row.value:
                        changes.append("令牌值")
                    if before["enabled"] != row.enabled:
                        changes.append("启用状态")
                    if before["sortno"] != row.sortno:
                        changes.append("排序")
                    if changes:
                        syslog.log_event(
                            actor=request.user, category="resource",
                            action="resource.static_token.update",
                            summary="编辑静态令牌「%s」：%s" % (
                                row.label, "、".join(changes)
                            ),
                            target_type="static_token", target_id=row.id,
                            target_label=row.label,
                            detail={
                                "key": row.key,
                                "changed_fields": changes,
                                "enabled": row.enabled,
                                "sortno": row.sortno,
                            },
                        )
        except IntegrityError:
            return redirect(_url(
                reverse("templates_tokens"), msg="tokendup",
                edit=form.token_id or None))
        return redirect(_url(reverse("templates_tokens"), msg="tokenok"))
    if action == "static_token_delete":
        form = IdForm(request.POST)
        form.is_valid()
        token_id = form.cleaned_data["id"]
        if token_id > 0:
            row = StaticToken.objects.filter(pk=token_id).first()
            if row is not None:
                label, key = row.label or row.key, row.key
                with transaction.atomic():
                    row.delete()
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.static_token.delete",
                        summary="删除静态令牌「%s」（%s）" % (label, key),
                        target_type="static_token", target_id=token_id,
                        target_label=label,
                        detail={"key": key},
                    )
        return redirect(_url(reverse("templates_tokens"), msg="tokendel"))
    return None


@login_required
def template_page(request):
    denied = require_perm(request, "templates.manage", raise_exception=True)
    if denied:
        return denied

    downloaded = _download(request)
    if downloaded is not None:
        return downloaded

    active_type = _type_or_default(request.GET.get("doc"))
    active_doc = active_type.code if active_type is not None else "rundown"
    active_fmt = _normalize_fmt(
        _fmt(request.GET.get("fmt")),
        active_type.source if active_type is not None else "rundown",
    )
    # 旧入口 ?edit_type=<id>：类型编辑已统一到详情页「类型设置」。
    edit_type_id = to_int(request.GET.get("edit_type"), 0)
    if edit_type_id > 0:
        edit_type = FormType.objects.filter(pk=edit_type_id).first()
        if edit_type is not None:
            return redirect(_url(
                reverse("templates_type", args=[edit_type.code]), tab="settings"))
    if request.method == "POST":
        response = _handle_actions(
            request, active_type, active_doc, active_fmt,
            back="/templates/?doc=%s&fmt=%s" % (active_doc, active_fmt),
        )
        if response is not None:
            return response

    if request.GET.get("new_type") == "1":
        return _render_list(request, open_editor=True)

    if request.GET.get("doc") or request.GET.get("fmt"):
        return render(request, "templates/detail.html", _detail_context(request, active_type, "files"))

    return _render_list(request)


@login_required
def template_type_detail(request, code: str):
    denied = require_perm(request, "templates.manage", raise_exception=True)
    if denied:
        return denied
    active_type = type_by_code(code)
    if active_type is None:
        raise Http404("表单类型不存在")

    active_fmt = _normalize_fmt(_fmt(request.GET.get("fmt")), active_type.source)
    tab = (request.GET.get("tab") or "files").strip()
    tab = tab if tab in TAB_KEYS else "files"
    downloaded = _download(request, default_kind=code, default_fmt=active_fmt)
    if downloaded is not None:
        return downloaded

    back = _url(reverse("templates_type", args=[code]), fmt=active_fmt, tab=tab)
    if request.method == "POST":
        response = _handle_actions(
            request, active_type, code, active_fmt, back=back, lock_kind=True)
        if response is not None:
            return response

    return render(request, "templates/detail.html", _detail_context(request, active_type, tab))


@login_required
def template_tokens(request):
    denied = require_perm(request, "templates.manage", raise_exception=True)
    if denied:
        return denied
    if request.method == "POST":
        response = _handle_static_actions(request)
        if response is not None:
            return response
    edit_id = to_int(request.GET.get("edit"), 0)
    edit_token = StaticToken.objects.filter(pk=edit_id).first() if edit_id > 0 else None
    token_tabs, active_token_group = _token_group_tabs(
        _token_groups(None),
        reverse("templates_tokens"),
        (request.GET.get("group") or "").strip(),
    )
    context = {
        "message": _msg_text(request),
        "list_url": reverse("templates"),
        "post_url": reverse("templates_tokens"),
        "token_groups": token_tabs,
        "active_token_group": active_token_group,
        "static_tokens": static_token_rows(),
        "token_editing": {
            "open": edit_token is not None,
            "id": edit_token.id if edit_token else 0,
            "key": edit_token.key if edit_token else "",
            "label": edit_token.label if edit_token else "",
            "value": edit_token.value if edit_token else "",
            "sortno": edit_token.sortno if edit_token else 0,
            "enabled": edit_token.enabled if edit_token else True,
        },
    }
    return render(request, "templates/tokens.html", context)


@login_required
def template_columns(request):
    """栏目字典：栏目 → 模板方案（source=rundown 的 FormType）。"""
    denied = require_perm(request, "templates.manage", raise_exception=True)
    if denied:
        return denied
    post_url = reverse("templates_columns")
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "col_add":
            form = ColumnAddForm(request.POST)
            form.is_valid()
            name = form.cleaned_data["name"]
            code = form.cleaned_data["template_code"]
            if name:
                existing = RundownCol.objects.filter(name=name).first()
                old_code = existing.template_code if existing else ""
                row, created = column_service.ensure_column(name, template_code=code)
                if created:
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.column.create",
                        summary="新增栏目「%s」" % name,
                        target_type="rundown_col", target_id=row.id,
                        target_label=name,
                        detail={"template_code": code},
                    )
                elif existing is not None and old_code != code:
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.column.update",
                        summary="调整栏目「%s」模板方案：%s → %s" % (
                            name, old_code or "未指定", code or "未指定"
                        ),
                        target_type="rundown_col", target_id=row.id,
                        target_label=name,
                        detail={"before": old_code, "after": code},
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
                before = {
                    "name": row.name,
                    "sortno": row.sortno,
                    "template_code": row.template_code,
                }
                try:
                    with transaction.atomic():
                        row = column_service.save_column(
                            row,
                            name=data["name"],
                            sortno=data["sortno"],
                            template_code=data["template_code"],
                        )
                        changes = []
                        if before["name"] != row.name:
                            changes.append("名称「%s」→「%s」" % (before["name"], row.name))
                        if before["sortno"] != row.sortno:
                            changes.append("排序 %d → %d" % (before["sortno"], row.sortno))
                        if before["template_code"] != row.template_code:
                            changes.append("模板方案 %s → %s" % (
                                before["template_code"] or "未指定",
                                row.template_code or "未指定",
                            ))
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
                                    "after": {
                                        "name": row.name,
                                        "sortno": row.sortno,
                                        "template_code": row.template_code,
                                    },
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
    # 使用统计：条目/节目单按 RundownItemColumn（含默认栏目）+ 稿件分类按 DocTag(kind=4)
    usage = column_service.column_usage()
    profiles = list(rd_templates.profile_options())
    profile_names = {row.code: row.name for row in profiles}
    rows = [
        {
            "id": row.id,
            "name": row.name,
            "sortno": row.sortno,
            "template_code": row.template_code,
            "template_name": profile_names.get(row.template_code, ""),
            "enabled": bool(getattr(row, "enabled", True)),
            "usage": usage.get(row.name, {}).get("rundowns", 0),
            "usage_items": usage.get(row.name, {}).get("items", 0),
            "usage_docs": usage.get(row.name, {}).get("docs", 0),
        }
        for row in columns
    ]
    return render(request, "templates/columns.html", {
        "message": _msg_text(request),
        "list_url": reverse("templates"),
        "post_url": post_url,
        "columns": rows,
        "profiles": profiles,
    })
