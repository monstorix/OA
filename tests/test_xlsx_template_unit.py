"""XLSX 模板体检：识别列表式/表单式，不校验具体版式输出。"""

from __future__ import annotations

from io import BytesIO

import pytest
from openpyxl import Workbook

from core.xlsx_template import XlsxTemplateError, inspect_xlsx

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
