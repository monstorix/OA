"""外部模板文件路径与格式常量（DOCX / XLSX）。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from django.conf import settings

MAX_TEMPLATE_SIZE = 8 * 1024 * 1024

RESERVE_KEEP = "keep"
RESERVE_TRIM = "trim"
RESERVE_POLICIES = {
    RESERVE_KEEP: "保留预留行（空行继续编号）",
    RESERVE_TRIM: "删除未用预留行",
}


def norm_reserve_policy(value: str | None) -> str:
    return value if value in RESERVE_POLICIES else RESERVE_KEEP


# 内部格式保持 docx/xlsx（python-docx/openpyxl 的填充入口）；对外描述保持中性，
# 上传同时接受开放文档格式（ODT/ODS），由 LibreOffice 转成内部格式后填充。
FORMAT_LABELS = {"docx": "文字文档", "xlsx": "表格文档"}
FORMAT_HINTS = {"docx": "DOCX / ODT", "xlsx": "XLSX / ODS"}
FORMAT_EXTENSIONS = {"docx": ".docx", "xlsx": ".xlsx"}
UPLOAD_SUFFIXES = {"docx": (".docx", ".odt"), "xlsx": (".xlsx", ".ods")}
ODF_FORMATS = {"docx": "odt", "xlsx": "ods"}
FORMAT_CONTENT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "odt": "application/vnd.oasis.opendocument.text",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "pdf": "application/pdf",
}
FILE_NAMES = {
    ("rundown", "docx"): "rundown_template.docx",
    ("rundown", "xlsx"): "rundown_template.xlsx",
    ("docform", "docx"): "docform_template.docx",
    ("docform", "xlsx"): "docform_template.xlsx",
    ("doc", "docx"): "doc_template.docx",
}


def _norm_kind(kind: str) -> str:
    """类型 code 与 OutputTpl.kind 同值；允许管理员自定义，空值回退标准类型。"""
    text = (kind or "").strip()
    return text[:20] if text else "rundown"


def _unique_kinds(kinds) -> list[str]:
    seen: set[str] = set()
    codes: list[str] = []
    for kind in kinds or ():
        code = _norm_kind(kind)
        if code not in seen:
            seen.add(code)
            codes.append(code)
    return codes


def _norm_fmt(fmt: str) -> str:
    return fmt if fmt in ("docx", "xlsx") else "docx"


def template_path(kind: str, fmt: str) -> Path:
    """旧版固定路径（单文件）；新版优先读 OutputTpl，见 ``resolve_template_path``。"""
    name = FILE_NAMES.get((_norm_kind(kind), _norm_fmt(fmt)))
    if name is None:
        # 稿件模板只支持文字文档：给一个必然不存在的路径，调用方按「无模板」处理。
        return Path(settings.MEDIA_ROOT) / "_unsupported_template"
    return Path(settings.MEDIA_ROOT) / name


def output_templates_for(kinds, fmt: str):
    """同一数据源下多个类型汇总的模板：默认在前，其余按上传顺序。"""
    from core.models import OutputTpl

    codes = _unique_kinds(kinds)
    if not codes:
        return OutputTpl.objects.none()
    return OutputTpl.objects.filter(kind__in=codes, fmt=_norm_fmt(fmt)).order_by(
        "-is_default", "id"
    )


def output_templates(kind: str, fmt: str):
    """当前单据 + 格式下的多套模板：默认在前，其余按上传顺序。"""
    return output_templates_for([kind], fmt)


def resolve_output_tpl(kind: str, fmt: str):
    """当前实际生效的模板：显式默认 → 最早一套 → 无。"""
    return output_templates(kind, fmt).first()


def output_tpl_path(tpl) -> Path | None:
    """指定模板的可用文件路径；文件缺失或存储不可达时返回 None。"""
    if tpl is None or not tpl.file:
        return None
    try:
        path = Path(tpl.file.path)
    except (NotImplementedError, ValueError):
        return None
    return path if path.exists() else None


def output_tpl_source_path(tpl) -> Path | None:
    """ODT/ODS 原始文件路径；没有留存或文件缺失时返回 None。"""
    if tpl is None or not tpl.source_file:
        return None
    try:
        path = Path(tpl.source_file.path)
    except (NotImplementedError, ValueError):
        return None
    return path if path.exists() else None


def resolve_template_info_for(kinds, fmt: str, tpl_id: int = 0) -> tuple[Path | None, str]:
    """按候选 kind 顺序统一解析并带回预留行策略。

    顺序：指定模板 → 各类型默认 → 各类型最早 → 旧版固定文件 → 无。
    旧版单文件（无 OutputTpl 记录）按 ``keep`` 处理，与既有行为一致。
    """
    from core.models import OutputTpl

    codes = _unique_kinds(kinds)
    fmt = _norm_fmt(fmt)
    chosen = None
    if tpl_id and codes:
        selected = OutputTpl.objects.filter(pk=tpl_id, kind__in=codes, fmt=fmt).first()
        path = output_tpl_path(selected)
        if path is not None:
            return path, norm_reserve_policy(selected.reserve_policy)
    for code in codes:
        tpl = OutputTpl.objects.filter(kind=code, fmt=fmt, is_default=True).first()
        path = output_tpl_path(tpl)
        if path is not None:
            return path, norm_reserve_policy(tpl.reserve_policy)
        if chosen is None and tpl is not None:
            chosen = tpl
    for code in codes:
        tpl = OutputTpl.objects.filter(kind=code, fmt=fmt).order_by("id").first()
        path = output_tpl_path(tpl)
        if path is not None:
            return path, norm_reserve_policy(tpl.reserve_policy)
        if chosen is None and tpl is not None:
            chosen = tpl
    for code in codes:
        legacy = template_path(code, fmt)
        if legacy.exists():
            return legacy, RESERVE_KEEP
    return None, norm_reserve_policy(chosen.reserve_policy if chosen else RESERVE_KEEP)


def resolve_template_info(kind: str, fmt: str, tpl_id: int = 0) -> tuple[Path | None, str]:
    """单类型版本；保留旧名供既有调用方使用。"""
    return resolve_template_info_for([kind], fmt, tpl_id)


def resolve_template(kind: str, fmt: str, tpl_id: int = 0) -> Path | None:
    """统一模板解析：指定模板 → 默认 → 最早 → 旧版固定文件 → None。

    下载、PDF 与批量导出都经此入口；``tpl_id`` 不属于该单据/格式或文件缺失时
    忽略并按默认顺序回退，不改变既有导出行为。
    """
    return resolve_template_info(kind, fmt, tpl_id)[0]



def resolve_template_path(kind: str, fmt: str) -> Path | None:
    """默认模板解析（不带指定 id）；保留旧名供既有调用方使用。"""
    return resolve_template(kind, fmt)


def save_output_template(kind: str, fmt: str, name: str, data: bytes, filename: str,
                         reserve_policy: str = RESERVE_KEEP,
                         source_data: bytes | None = None,
                         source_filename: str = ""):
    """新增一套模板；该格式的第一套自动成为默认。

    ``source_data`` 用于 ODT/ODS 上传：``file`` 存转换后的工作副本，
    ``source_file`` 保留原始文件，下载模板时优先返回原始格式。
    """
    from django.core.files.base import ContentFile

    from core.models import OutputTpl

    kind, fmt = _norm_kind(kind), _norm_fmt(fmt)
    tpl = OutputTpl(kind=kind, fmt=fmt, name=name,
                    reserve_policy=norm_reserve_policy(reserve_policy))
    tpl.file.save(filename, ContentFile(data), save=False)
    if source_data is not None and source_filename:
        tpl.source_file.save(source_filename, ContentFile(source_data), save=False)
    tpl.is_default = not OutputTpl.objects.filter(kind=kind, fmt=fmt).exists()
    tpl.save()
    return tpl


def update_output_template_policy(pk: int, reserve_policy: str) -> bool:
    """修改一套模板的预留行策略；只影响该模板，不改变默认模板关系。"""
    from core.models import OutputTpl

    tpl = OutputTpl.objects.filter(pk=pk).first()
    if tpl is None:
        return False
    tpl.reserve_policy = norm_reserve_policy(reserve_policy)
    tpl.save(update_fields=["reserve_policy"])
    return True


def set_default_output_template(kind: str, fmt: str, pk: int) -> bool:
    """把指定模板设为默认；同单据 + 格式只保留一个默认。"""
    from django.db import transaction

    from core.models import OutputTpl

    kind, fmt = _norm_kind(kind), _norm_fmt(fmt)
    with transaction.atomic():
        rows = OutputTpl.objects.filter(kind=kind, fmt=fmt)
        if not rows.filter(pk=pk).exists():
            return False
        rows.update(is_default=False)
        OutputTpl.objects.filter(pk=pk).update(is_default=True)
    return True


def delete_output_template(pk: int) -> bool:
    from core.models import OutputTpl

    tpl = OutputTpl.objects.filter(pk=pk).first()
    if tpl is None:
        return False
    kind, fmt, was_default = tpl.kind, tpl.fmt, tpl.is_default
    storage, name = tpl.file.storage, tpl.file.name
    source_storage, source_name = (
        (tpl.source_file.storage, tpl.source_file.name) if tpl.source_file else (None, "")
    )
    tpl.delete()
    if name:
        storage.delete(name)
    if source_name:
        source_storage.delete(source_name)
    if was_default:
        first = OutputTpl.objects.filter(kind=kind, fmt=fmt).order_by("id").first()
        if first is not None:
            OutputTpl.objects.filter(pk=first.pk).update(is_default=True)
    return True


def template_info(kind: str, fmt: str) -> dict:
    kind, fmt = _norm_kind(kind), _norm_fmt(fmt)
    path = resolve_template_path(kind, fmt)
    tpl = resolve_output_tpl(kind, fmt)
    if path is None:
        return {
            "exists": False,
            "missing_default": tpl is not None,
            "size": 0, "time": "", "kind": kind, "fmt": fmt,
            "label": FORMAT_LABELS[fmt],
            "name": tpl.name if tpl else "",
            "tpl_id": tpl.id if tpl else 0,
            "reserve_policy": norm_reserve_policy(tpl.reserve_policy if tpl else RESERVE_KEEP),
        }
    stat = path.stat()
    return {
        "exists": True,
        "missing_default": False,
        "size": round(stat.st_size / 1024, 1),
        "time": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
        "kind": kind,
        "fmt": fmt,
        "label": FORMAT_LABELS[fmt],
        "name": tpl.name if tpl else "",
        "tpl_id": tpl.id if tpl else 0,
        "reserve_policy": norm_reserve_policy(tpl.reserve_policy if tpl else RESERVE_KEEP),
    }


def delete_template(kind: str, fmt: str) -> bool:
    path = template_path(kind, fmt)
    if not path.exists():
        return False
    path.unlink()
    return True
