"""打印页的「输出方式」选择：文件模板优先，旧版网页版式兜底。

本模块只做纯数据归一化，不查库、不依赖业务模型；业务视图负责把
旧版网页模板与文件模板整理成字典列表后传入。
"""

from __future__ import annotations

from dataclasses import dataclass

MODES = ("docx", "xlsx", "web")
FORMAT_LABELS = {"docx": "Word", "xlsx": "Excel", "web": "网页版式"}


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


def _file_choices(fmt: str, rows: list[dict], legacy: bool) -> list[PrintChoice]:
    label = FORMAT_LABELS[fmt]
    if rows:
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
    if legacy:
        return [PrintChoice(f"{fmt}:0", fmt, 0, f"{label} 模板 · 旧版单文件", fmt)]
    return []


def build_print_choices(
    *,
    legacy_templates: list[dict] | None = None,
    docx_templates: list[dict] | None = None,
    xlsx_templates: list[dict] | None = None,
    docx_legacy: bool = False,
    xlsx_legacy: bool = False,
) -> list[PrintChoice]:
    """文件模板在前、旧版网页版式在后；网页版式始终保留一个选项。"""
    legacy_templates = legacy_templates or []
    choices = []
    choices.extend(_file_choices("docx", docx_templates or [], docx_legacy))
    choices.extend(_file_choices("xlsx", xlsx_templates or [], xlsx_legacy))
    web_label = "网页版式（旧版） · 默认模板" if legacy_templates else "网页版式（旧版）"
    choices.append(PrintChoice("web:0", "web", 0, web_label, "web"))
    for row in legacy_templates:
        choices.append(PrintChoice(
            f"web:{row['id']}", "web", int(row["id"]),
            f"网页版式（旧版） · {row.get('name') or '未命名模板'}", "web",
        ))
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
    legacy_tpl_id: int = 0,
    legacy_tpl_present: bool = False,
    docx_tpl_id: int = 0,
    docx_tpl_present: bool = False,
    xlsx_tpl_id: int = 0,
    xlsx_tpl_present: bool = False,
) -> PrintChoice:
    """按「显式 out → 显式格式参数 → 文件模板优先 → 网页版式」选择。"""
    params = {"web": legacy_tpl_id, "docx": docx_tpl_id, "xlsx": xlsx_tpl_id}
    if out in MODES:
        chosen = _find(choices, out, params[out])
        if chosen is None:
            chosen = next((row for row in choices if row.mode == out), None)
        if chosen is not None:
            return chosen
    explicit = (
        ("docx", docx_tpl_id, docx_tpl_present),
        ("xlsx", xlsx_tpl_id, xlsx_tpl_present),
        ("web", legacy_tpl_id, legacy_tpl_present),
    )
    for mode, template_id, present in explicit:
        if not present:
            continue
        chosen = _find(choices, mode, template_id)
        if chosen is not None:
            return chosen
    for mode in ("docx", "xlsx", "web"):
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

