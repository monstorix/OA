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


def template_path(kind: str, fmt: str) -> Path:
    key = (kind if kind in ("rundown", "docform") else "rundown", fmt if fmt in ("docx", "xlsx") else "docx")
    return Path(settings.MEDIA_ROOT) / FILE_NAMES[key]


def template_info(kind: str, fmt: str) -> dict:
    path = template_path(kind, fmt)
    if not path.exists():
        return {"exists": False, "size": 0, "time": "", "kind": kind, "fmt": fmt,
                "label": FORMAT_LABELS[fmt]}
    stat = path.stat()
    return {
        "exists": True,
        "size": round(stat.st_size / 1024, 1),
        "time": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
        "kind": kind,
        "fmt": fmt,
        "label": FORMAT_LABELS[fmt],
    }


def delete_template(kind: str, fmt: str) -> bool:
    path = template_path(kind, fmt)
    if not path.exists():
        return False
    path.unlink()
    return True
