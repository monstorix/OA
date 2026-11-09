"""打印输出方式选择：文件模板优先，无模板时系统内置。"""

from __future__ import annotations

import pytest

from core.output.print_options import build_print_choices, select_print_choice

pytestmark = pytest.mark.unit


def _file_rows(*rows):
    return [
        {
            "id": tpl_id,
            "name": name,
            "type_name": "串联单",
            "default": default,
            "exists": exists,
        }
        for tpl_id, name, default, exists in rows
    ]


def _choices(**overrides):
    data = {
        "docx_templates": _file_rows((3, "标准版", True, True), (4, "手签版", False, True)),
        "xlsx_templates": _file_rows((5, "表格版", True, True)),
    }
    data.update(overrides)
    return build_print_choices(**data)


def test_file_templates_and_builtin_choices():
    choices = _choices()
    assert [row.mode for row in choices] == [
        "docx", "docx", "docx", "xlsx", "xlsx"]
    assert choices[0].template_id == 0
    assert choices[-1].template_id == 5


def test_no_templates_falls_back_to_builtin():
    choices = build_print_choices(xlsx_available=False)
    assert [row.mode for row in choices] == ["docx"]
    assert choices[0].label == "Word 模板 · 系统内置版式"
    assert select_print_choice(choices).value == "docx:0"


def test_default_prefers_docx():
    chosen = select_print_choice(_choices())
    assert chosen.value == "docx:0"
    assert chosen.mode == "docx"


def test_explicit_docx_template_selects_docx():
    chosen = select_print_choice(_choices(), docx_tpl_id=4, docx_tpl_present=True)
    assert chosen.value == "docx:4"
    assert chosen.mode == "docx"


def test_out_selects_xlsx():
    chosen = select_print_choice(_choices(), out="xlsx")
    assert chosen.value == "xlsx:0"
    assert chosen.mode == "xlsx"


def test_unknown_file_template_id_falls_back_to_mode_default():
    chosen = select_print_choice(_choices(), docx_tpl_id=999, docx_tpl_present=True)
    assert chosen.value == "docx:0"


def test_missing_file_is_marked_in_label():
    choices = _choices(docx_templates=_file_rows((3, "标准版", True, False)))
    assert "文件缺失" in choices[1].label
