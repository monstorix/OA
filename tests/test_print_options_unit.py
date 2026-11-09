"""打印输出方式选择：文件模板优先、旧版网页版式兜底。"""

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
        "legacy_templates": [{"id": 7, "name": "旧横版"}, {"id": 8, "name": "旧纵版"}],
        "docx_templates": _file_rows((3, "标准版", True, True), (4, "手签版", False, True)),
        "xlsx_templates": _file_rows((5, "表格版", True, True)),
    }
    data.update(overrides)
    return build_print_choices(**data)


def test_file_templates_come_before_web():
    choices = _choices()
    assert [row.mode for row in choices] == [
        "docx", "docx", "docx", "xlsx", "xlsx", "web", "web", "web"]
    assert choices[-1].label.startswith("网页版式（旧版）")


def test_default_prefers_file_template():
    chosen = select_print_choice(_choices())
    assert chosen.value == "docx:0"
    assert chosen.mode == "docx"


def test_explicit_legacy_template_selects_web():
    chosen = select_print_choice(_choices(), legacy_tpl_id=8, legacy_tpl_present=True)
    assert chosen.value == "web:8"
    assert chosen.mode == "web"


def test_explicit_docx_template_selects_docx():
    chosen = select_print_choice(_choices(), docx_tpl_id=4, docx_tpl_present=True)
    assert chosen.value == "docx:4"
    assert chosen.mode == "docx"


def test_out_selects_xlsx():
    chosen = select_print_choice(_choices(), out="xlsx")
    assert chosen.value == "xlsx:0"
    assert chosen.mode == "xlsx"


def test_out_web_selects_legacy():
    chosen = select_print_choice(_choices(), out="web")
    assert chosen.mode == "web"
    assert chosen.value == "web:0"


def test_without_file_templates_defaults_to_web():
    choices = _choices(docx_templates=[], xlsx_templates=[])
    chosen = select_print_choice(choices)
    assert chosen.mode == "web"
    assert chosen.value == "web:0"


def test_unknown_file_template_id_falls_back_to_mode_default():
    chosen = select_print_choice(_choices(), docx_tpl_id=999, docx_tpl_present=True)
    assert chosen.value == "docx:0"


def test_legacy_single_file_is_a_file_choice():
    choices = build_print_choices(docx_legacy=True)
    assert choices[0].value == "docx:0"
    assert "旧版单文件" in choices[0].label
    assert select_print_choice(choices).mode == "docx"


def test_missing_file_is_marked_in_label():
    choices = _choices(docx_templates=_file_rows((3, "标准版", True, False)))
    assert "文件缺失" in choices[1].label
