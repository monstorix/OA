"""XLSX 模板体检：识别列表式/表单式，不校验具体版式输出。"""

from __future__ import annotations

from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook

from core.output.xlsx import XlsxTemplateError, fill_xlsx_table, inspect_xlsx

pytestmark = pytest.mark.unit


def test_inspect_xlsx_reports_list_rows():
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "播出日期：{date}"
    for row in range(2, 5):
        sheet.cell(row=row, column=1, value="{i_seq}")
        sheet.cell(row=row, column=2, value="{i_title}")
    buffer = BytesIO()
    workbook.save(buffer)

    result = inspect_xlsx(buffer.getvalue(), "rundown")
    layout = result["layout"][0]
    assert layout["mode"] == "list"
    assert layout["reserved_rows"] == 3
    assert layout["per_page"] == 3
    assert layout["token_rows"] == [2, 3, 4]
    assert not result["unknown"]


def test_inspect_xlsx_reports_form_layout():
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "标题"
    sheet["B1"] = "{i_title}"
    sheet["A2"] = "记者"
    sheet["B2"] = "{i_reporter}"
    buffer = BytesIO()
    workbook.save(buffer)

    result = inspect_xlsx(buffer.getvalue(), "docform")
    layout = result["layout"][0]
    assert layout["mode"] == "form"
    assert layout["per_page"] == 1


def test_inspect_xlsx_rejects_broken_file():
    with pytest.raises(XlsxTemplateError):
        inspect_xlsx(b"not a xlsx", "rundown")


def test_inspect_xlsx_rejects_zip_bomb():
    """高压缩比 XLSX 必须在 openpyxl 解析前被拒绝。"""
    import zipfile

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b"0" * (2 * 1024 * 1024))
    with pytest.raises(XlsxTemplateError):
        inspect_xlsx(buffer.getvalue(), "rundown")


def test_fill_xlsx_table_keeps_user_text_out_of_formulas(tmp_path):
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "{title}"
    sheet["A2"] = "{i_title}"
    sheet["A3"] = "=1+2"
    template = tmp_path / "template.xlsx"
    workbook.save(template)

    data = fill_xlsx_table(
        template,
        {"{title}": '=HYPERLINK("http://evil.example")'},
        [{"{i_title}": "=1+1"}],
    )
    result = load_workbook(BytesIO(data))
    cells = result.active
    assert cells["A1"].data_type == "s"
    assert cells["A1"].value == '=HYPERLINK("http://evil.example")'
    assert cells["A2"].data_type == "s"
    assert cells["A2"].value == "=1+1"
    assert cells["A3"].data_type == "f"
    assert cells["A3"].value == "=1+2"
