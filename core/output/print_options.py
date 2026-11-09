"""打印页的「输出方式」选择：只保留文件模板，无模板时用系统内置版式。

本模块只做纯数据归一化，不查库、不依赖业务模型；业务视图负责把
文件模板整理成字典列表后传入。
"""

from __future__ import annotations

from dataclasses import dataclass

MODES = ("docx", "xlsx")
FORMAT_LABELS = {"docx": "Word", "xlsx": "Excel"}


@dataclass(frozen=True)
class PrintChoice:
    value: str
    mode: str
    template_id: int
    label: str
    format: str = ""
    is_default: bool = False

    def as_dict(self) -> dict:
        return {
            "value": self.value,
            "mode": self.mode,
            "template_id": self.template_id,
            "label": self.label,
            "format": self.format,
            "default": self.is_default,
        }


def _file_choices(fmt: str, rows: list[dict]) -> list[PrintChoice]:
    label = FORMAT_LABELS[fmt]
    if not rows:
        return [PrintChoice(
            f"{fmt}:0", fmt, 0, f"{label} 模板 · 系统内置版式", fmt)]
    choices = [PrintChoice(
        f"{fmt}:0", fmt, 0, f"{label} 模板 · 自动选择", fmt)]
    for row in rows:
        suffix = "（默认）" if row.get("default") else ""
        if row.get("exists") is False:
            suffix += "（文件缺失）"
        choices.append(PrintChoice(
            f"{fmt}:{row['id']}", fmt, int(row["id"]),
            f"{label} · {row.get('type_name') or label} · {row.get('name') or '未命名模板'}{suffix}",
            fmt, bool(row.get("default")),
        ))
    return choices


def build_print_choices(
    *,
    docx_templates: list[dict] | None = None,
    xlsx_templates: list[dict] | None = None,
    xlsx_available: bool = True,
) -> list[PrintChoice]:
    """文件模板在前；没有模板时给一个“系统内置版式”选项。"""
    choices = _file_choices("docx", docx_templates or [])
    if xlsx_available:
        choices.extend(_file_choices("xlsx", xlsx_templates or []))
    return choices


def _find(choices: list[PrintChoice], mode: str, template_id: int) -> PrintChoice | None:
    exact = next(
        (row for row in choices if row.mode == mode and row.template_id == template_id),
        None,
    )
    if exact is not None:
        return exact
    if template_id:
        return next(
            (row for row in choices if row.mode == mode and row.template_id == 0),
            None,
        )
    return None


def select_print_choice(
    choices: list[PrintChoice],
    *,
    out: str = "",
    docx_tpl_id: int = 0,
    docx_tpl_present: bool = False,
    xlsx_tpl_id: int = 0,
    xlsx_tpl_present: bool = False,
) -> PrintChoice:
    """按「显式 out → 显式格式参数 → Word 优先」选择。"""
    params = {"docx": docx_tpl_id, "xlsx": xlsx_tpl_id}
    if out in MODES:
        chosen = _find(choices, out, params[out])
        if chosen is None:
            chosen = next((row for row in choices if row.mode == out), None)
        if chosen is not None:
            return chosen
    explicit = (
        ("docx", docx_tpl_id, docx_tpl_present),
        ("xlsx", xlsx_tpl_id, xlsx_tpl_present),
    )
    for mode, template_id, present in explicit:
        if not present:
            continue
        chosen = _find(choices, mode, template_id)
        if chosen is not None:
            return chosen
    for mode in MODES:
        chosen = next((row for row in choices if row.mode == mode), None)
        if chosen is not None:
            return chosen
    return choices[0]


def effective_file_row(rows: list[dict], template_id: int = 0) -> dict | None:
    """选中模板对应的行；未指定时取第一条文件可用的（与解析顺序一致）。"""
    if template_id:
        row = next((item for item in rows if int(item["id"]) == template_id), None)
        if row is not None:
            return row
    return next(
        (item for item in rows if item.get("exists") is not False),
        rows[0] if rows else None,
    )
