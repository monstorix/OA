"""XLSX 外部模板体检（G6）：只观察识别结果，不修改填充行为。

诊断用于说明引擎如何理解模板（列表式/表单式/多区块、预留行与容量），
不作为固定样例断言；识别规则调整后，诊断输出随之更新即可。
"""

from __future__ import annotations

import io
import re

from openpyxl import load_workbook

from core.template_fields import scan_tokens, unknown_tokens

ITEM_TOKEN_RE = re.compile(r"\{i_[A-Za-z0-9_]+\}")


class XlsxTemplateError(ValueError):
    pass


def _row_signature(sheet, row: int) -> tuple:
    return tuple(
        (col, tuple(ITEM_TOKEN_RE.findall(value)))
        for col in range(1, sheet.max_column + 1)
        for value in [sheet.cell(row=row, column=col).value]
        if isinstance(value, str) and "{i_" in value
    )


def _is_list_rows(sheet, rows: list[int]) -> bool:
    if len(rows) < 2:
        return False
    if rows[-1] - rows[0] + 1 != len(rows):
        return False
    first = _row_signature(sheet, rows[0])
    return bool(first) and all(_row_signature(sheet, row) == first for row in rows[1:])


def _sheet_layout(sheet) -> dict:
    rows = [row for row in range(1, sheet.max_row + 1) if _row_signature(sheet, row)]
    tokens: set[str] = set()
    for row in range(1, sheet.max_row + 1):
        for col in range(1, sheet.max_column + 1):
            value = sheet.cell(row=row, column=col).value
            if isinstance(value, str):
                tokens.update(ITEM_TOKEN_RE.findall(value))
    if not rows:
        return {"sheet": sheet.title, "mode": "header", "reserved_rows": 0,
                "per_page": 0, "token_rows": [], "tokens": []}
    list_like = len(rows) == 1 or _is_list_rows(sheet, rows)
    consecutive = rows[-1] - rows[0] + 1 == len(rows)
    if list_like:
        mode, per_page = "list", len(rows)
    elif consecutive:
        mode, per_page = "form", 1
    else:
        mode, per_page = "blocks", None
    return {
        "sheet": sheet.title,
        "mode": mode,
        "reserved_rows": len(rows),
        "per_page": per_page,
        "token_rows": rows,
        "tokens": sorted(tokens),
    }


def inspect_xlsx(data: bytes, kind: str) -> dict:
    """上传前检查：工作簿结构、令牌与版式诊断。"""
    try:
        workbook = load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:  # noqa: BLE001 —— 统一转成可读错误
        raise XlsxTemplateError("文件不是有效的 XLSX 文档") from exc
    tokens: set[str] = set()
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    tokens.update(scan_tokens(cell.value))
    return {
        "tokens": tokens,
        "unknown": unknown_tokens(kind, tokens),
        "has_item": any(token.startswith("{i_") for token in tokens),
        "count": len(tokens),
        "layout": [_sheet_layout(sheet) for sheet in workbook.worksheets],
    }
