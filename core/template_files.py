"""外部模板文件路径与格式常量（DOCX / XLSX）。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from django.conf import settings

MAX_TEMPLATE_SIZE = 8 * 1024 * 1024

FORMAT_LABELS = {"docx": "Word (.docx)", "xlsx": "Excel (.xlsx)"}
FORMAT_EXTENSIONS = {"docx": ".docx", "xlsx": ".xlsx"}
FORMAT_CONTENT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
FILE_NAMES = {
    ("rundown", "docx"): "rundown_template.docx",
    ("rundown", "xlsx"): "rundown_template.xlsx",
    ("docform", "docx"): "docform_template.docx",
    ("docform", "xlsx"): "docform_template.xlsx",
}


def _norm_kind(kind: str) -> str:
    return kind if kind in ("rundown", "docform") else "rundown"


def _norm_fmt(fmt: str) -> str:
    return fmt if fmt in ("docx", "xlsx") else "docx"


def template_path(kind: str, fmt: str) -> Path:
    """旧版固定路径（单文件）；新版优先读 OutputTpl，见 ``resolve_template_path``。"""
    return Path(settings.MEDIA_ROOT) / FILE_NAMES[(_norm_kind(kind), _norm_fmt(fmt))]


def output_templates(kind: str, fmt: str):
    """当前单据 + 格式下的多套模板：默认在前，其余按上传顺序。"""
    from core.models import OutputTpl

    return OutputTpl.objects.filter(kind=_norm_kind(kind), fmt=_norm_fmt(fmt)).order_by(
        "-is_default", "id"
    )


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


def resolve_template(kind: str, fmt: str, tpl_id: int = 0) -> Path | None:
    """统一模板解析：指定模板 → 默认 → 最早 → 旧版固定文件 → None。

    下载、PDF 与批量导出都经此入口；``tpl_id`` 不属于该单据/格式或文件缺失时
    忽略并按默认顺序回退，不改变既有导出行为。
    """
    kind, fmt = _norm_kind(kind), _norm_fmt(fmt)
    if tpl_id:
        from core.models import OutputTpl

        selected = OutputTpl.objects.filter(pk=tpl_id, kind=kind, fmt=fmt).first()
        path = output_tpl_path(selected)
        if path is not None:
            return path
    path = output_tpl_path(resolve_output_tpl(kind, fmt))
    if path is not None:
        return path
    legacy = template_path(kind, fmt)
    return legacy if legacy.exists() else None


def resolve_template_path(kind: str, fmt: str) -> Path | None:
    """默认模板解析（不带指定 id）；保留旧名供既有调用方使用。"""
    return resolve_template(kind, fmt)


def save_output_template(kind: str, fmt: str, name: str, data: bytes, filename: str):
    """新增一套模板；该格式的第一套自动成为默认。"""
    from django.core.files.base import ContentFile

    from core.models import OutputTpl

    kind, fmt = _norm_kind(kind), _norm_fmt(fmt)
    tpl = OutputTpl(kind=kind, fmt=fmt, name=name)
    tpl.file.save(filename, ContentFile(data), save=False)
    tpl.is_default = not OutputTpl.objects.filter(kind=kind, fmt=fmt).exists()
    tpl.save()
    return tpl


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
    tpl.delete()
    if name:
        storage.delete(name)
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
    }


def delete_template(kind: str, fmt: str) -> bool:
    path = template_path(kind, fmt)
    if not path.exists():
        return False
    path.unlink()
    return True
