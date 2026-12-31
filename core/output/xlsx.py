"""XLSX 外部模板体检（G6）：只观察识别结果，不修改填充行为。

诊断用于说明引擎如何理解模板（列表式/表单式/多区块、预留行与容量），
不作为固定样例断言；识别规则调整后，诊断输出随之更新即可。
"""

from __future__ import annotations

import io
import re
from copy import copy
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell

from core.output.contracts import scan_tokens, unknown_tokens
from core.output.layout import is_list_rows, row_signature
from core.output.zip_safety import ZipSafetyError, check_zip_safety

ITEM_TOKEN_RE = re.compile(r"\{i_[A-Za-z0-9_]+\}")


class XlsxTemplateError(ValueError):
    pass


def _assign_text(cell, text: str) -> None:
    """写入文本，避免以等号开头的用户数据被 Excel 当成公式。"""
    if cell.data_type == "f":
        cell.value = text
        return
    cell.value = text
    if cell.data_type == "f":
        cell.data_type = "s"


def _assign_value(cell, value) -> None:
    if isinstance(value, str):
        _assign_text(cell, value)
    else:
        cell.value = value


def _template_formula(cell) -> bool:
    return cell.data_type == "f"


def _row_signature(sheet, row: int) -> tuple:
    return row_signature(
        (col, ITEM_TOKEN_RE.findall(value))
        for col in range(1, sheet.max_column + 1)
        for value in [sheet.cell(row=row, column=col).value]
        if isinstance(value, str) and "{i_" in value
    )


def _is_list_rows(sheet, rows: list[int]) -> bool:
    return is_list_rows(rows, lambda row: _row_signature(sheet, row))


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
    """上传前检查：ZIP 结构/解压体积、令牌与版式诊断。"""
    try:
        check_zip_safety(data, required=("xl/workbook.xml",))
    except ZipSafetyError as exc:
        raise XlsxTemplateError("文件不是有效的 XLSX 文档") from exc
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


def fill_xlsx_table(path: Path, header_values: dict[str, str],
                    item_values: list[dict[str, str]],
                    reserve_policy: str = "keep") -> bytes:
    """通用列表/表单填充：按 {i_*} 条目块克隆，保留样式/行高/合并单元格。

    数据值由业务域适配器提供；本函数不感知串联单、稿件等业务字段。
    """
    workbook = load_workbook(path)
    for sheet in workbook.worksheets:
        max_row = sheet.max_row
        max_col = sheet.max_column
        block_rows = []
        for row_index in range(1, max_row + 1):
            if any(
                isinstance(sheet.cell(row=row_index, column=col_index).value, str)
                and "{i_" in sheet.cell(row=row_index, column=col_index).value
                for col_index in range(1, max_col + 1)
            ):
                block_rows.append(row_index)
        block_start = min(block_rows) if block_rows else 0
        block_end = max(block_rows) if block_rows else 0
        block_h = block_end - block_start + 1 if block_rows else 0
        item_count = len(item_values)

        def _signature(row_index: int) -> tuple:
            return row_signature(
                (col_index, re.findall(r"\{i_[A-Za-z0-9_]+\}", value))
                for col_index in range(1, max_col + 1)
                for value in [sheet.cell(row=row_index, column=col_index).value]
                if isinstance(value, str) and "{i_" in value
            )

        list_like = bool(block_rows) and is_list_rows(
            list(range(block_start, block_end + 1)), _signature
        )

        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    text = cell.value
                    for key, replacement in header_values.items():
                        text = text.replace(key, replacement)
                    if text != cell.value:
                        _assign_text(cell, text)

        if not block_rows:
            continue

        style_rows = []
        for offset in range(block_h):
            source_row = block_start + offset
            cells = {}
            for col_index in range(1, max_col + 1):
                source = sheet.cell(row=source_row, column=col_index)
                cells[col_index] = {
                    "value": source.value,
                    "formula": _template_formula(source),
                    "style": {
                        "font": copy(source.font) if source.has_style else None,
                        "fill": copy(source.fill) if source.has_style else None,
                        "border": copy(source.border) if source.has_style else None,
                        "alignment": copy(source.alignment) if source.has_style else None,
                        "protection": copy(source.protection) if source.has_style else None,
                        "number_format": source.number_format,
                    },
                }
            style_rows.append({"height": sheet.row_dimensions[source_row].height, "cells": cells})
        block_merges = [
            m for m in sheet.merged_cells.ranges
            if m.min_row >= block_start and m.max_row <= block_end
        ]
        below_merges = [m for m in sheet.merged_cells.ranges if m.min_row > block_end]
        row_merges = [
            m for m in block_merges
            if m.min_row == block_start and m.max_row == block_start
        ]
        blank = {}
        for row_index in range(block_start, block_end + 1):
            for col_index in range(1, max_col + 1):
                value = sheet.cell(row=row_index, column=col_index).value
                if isinstance(value, str):
                    for token in re.findall(r"\{i_[A-Za-z0-9_]+\}", value):
                        blank[token] = ""
        below_heights = {
            row_index: sheet.row_dimensions[row_index].height
            for row_index in range(block_end + 1, max_row + 1)
            if sheet.row_dimensions[row_index].height is not None
        }

        unit_h = 1 if list_like else block_h
        if list_like:
            units = max(item_count, block_h) if reserve_policy == "keep" else item_count
        else:
            units = item_count
        delta = units * unit_h - block_h
        removed = -delta if list_like and delta < 0 else 0
        if delta > 0:
            sheet.insert_rows(block_end + 1, delta)
            for row_index, height in below_heights.items():
                sheet.row_dimensions[row_index + delta].height = height
            current = {str(m): m for m in sheet.merged_cells.ranges}
            for merged in below_merges:
                shifted_str = "%s:%s" % (
                    sheet.cell(row=merged.min_row + delta, column=merged.min_col).coordinate,
                    sheet.cell(row=merged.max_row + delta, column=merged.max_col).coordinate,
                )
                if shifted_str not in current:
                    try:
                        sheet.merged_cells.ranges.remove(merged)
                    except (KeyError, ValueError):
                        pass
                    sheet.merge_cells(
                        start_row=merged.min_row + delta, start_column=merged.min_col,
                        end_row=merged.max_row + delta, end_column=merged.max_col,
                    )
        elif removed:
            for merged in block_merges:
                if merged.min_row >= block_start + units and merged.max_row <= block_end:
                    try:
                        sheet.merged_cells.ranges.remove(merged)
                    except (KeyError, ValueError):
                        pass
            for merged in below_merges:
                try:
                    sheet.merged_cells.ranges.remove(merged)
                except (KeyError, ValueError):
                    pass
            sheet.delete_rows(block_start + units, removed)
            for row_index, height in below_heights.items():
                sheet.row_dimensions[row_index - removed].height = height
            for merged in below_merges:
                try:
                    sheet.merge_cells(
                        start_row=merged.min_row - removed, start_column=merged.min_col,
                        end_row=merged.max_row - removed, end_column=merged.max_col,
                    )
                except ValueError:
                    pass

        for unit in range(units):
            if unit < item_count:
                values = item_values[unit]
            else:
                values = dict(blank)
                if "{i_seq}" in values:
                    values["{i_seq}"] = str(unit + 1)
            for offset in range(unit_h):
                target_row = block_start + unit * unit_h + offset
                if target_row != block_start + offset:
                    if style_rows[offset]["height"] is not None:
                        sheet.row_dimensions[target_row].height = style_rows[offset]["height"]
                    for col_index, info in style_rows[offset]["cells"].items():
                        style = info["style"]
                        target = sheet.cell(row=target_row, column=col_index)
                        if info["formula"]:
                            target.value = info["value"]
                        else:
                            _assign_value(target, info["value"])
                        if style["font"] is not None:
                            target.font = copy(style["font"])
                            target.fill = copy(style["fill"])
                            target.border = copy(style["border"])
                            target.alignment = copy(style["alignment"])
                            target.protection = copy(style["protection"])
                        target.number_format = style["number_format"]
                    if list_like:
                        if target_row > block_end:
                            for merged in row_merges:
                                try:
                                    sheet.merge_cells(
                                        start_row=target_row, start_column=merged.min_col,
                                        end_row=target_row, end_column=merged.max_col,
                                    )
                                except ValueError:
                                    pass
                    else:
                        for merged in block_merges:
                            sheet.merge_cells(
                                start_row=merged.min_row + unit * unit_h,
                                start_column=merged.min_col,
                                end_row=merged.max_row + unit * unit_h,
                                end_column=merged.max_col,
                            )
                for col_index in range(1, max_col + 1):
                    cell = sheet.cell(row=target_row, column=col_index)
                    if isinstance(cell.value, str) and "{i_" in cell.value:
                        text = cell.value
                        for key, replacement in values.items():
                            text = text.replace(key, replacement)
                        _assign_text(cell, text)

        if item_count == 0 and not list_like:
            for row_index in range(block_start, block_end + 1):
                for col_index in range(1, max_col + 1):
                    cell = sheet.cell(row=row_index, column=col_index)
                    if isinstance(cell.value, str) and "{i_" in cell.value:
                        for token in blank:
                            _assign_text(cell, cell.value.replace(token, ""))

    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


DOCFORM_ITEM_TOKENS = (
    "{i_seq}", "{i_title}", "{i_title_full}", "{i_reporter}", "{i_gjdate}",
    "{i_doctype}", "{i_type}", "{i_tags}", "{i_status}", "{i_docid}", "{i_content}",
)


def _fill_sheet_tokens(sheet, values: dict[str, str]) -> None:
    """替换整张表里的字符串令牌；合并区域的非左上角单元格不可写，直接跳过。"""
    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell, MergedCell) or not isinstance(cell.value, str):
                continue
            text = cell.value
            for key, value in values.items():
                text = text.replace(key, value)
            if text != cell.value:
                _assign_text(cell, text)


def _token_rows(sheet) -> list[int]:
    return [
        row_index
        for row_index in range(1, sheet.max_row + 1)
        if any(
            isinstance(sheet.cell(row=row_index, column=col_index).value, str)
            and "{i_" in sheet.cell(row=row_index, column=col_index).value
            for col_index in range(1, sheet.max_column + 1)
        )
    ]


def _content_lines(sheet) -> tuple[set[int], set[int]]:
    """返回有内容或有合并区域的占用行、列；空行/空列可作为槽位分隔线。"""
    used_rows: set[int] = set()
    used_cols: set[int] = set()
    for row in sheet.iter_rows():
        for cell in row:
            if cell.value is not None:
                used_rows.add(cell.row)
                used_cols.add(cell.column)
    for rng in sheet.merged_cells.ranges:
        used_rows.update(range(rng.min_row, rng.max_row + 1))
        used_cols.update(range(rng.min_col, rng.max_col + 1))
    return used_rows, used_cols


def _line_bands(used: set[int]) -> dict[int, int]:
    """把连续占用行/列归为一个带；用于区分并排或上下排布的区域。"""
    bands: dict[int, int] = {}
    index = -1
    previous = None
    for line in sorted(used):
        if previous is None or line != previous + 1:
            index += 1
        bands[line] = index
        previous = line
    return bands


def _slot_cells(sheet) -> list[list[tuple[int, int]]]:
    """识别同一工作表内的多个填充区域（槽位）。

    以出现次数最多的条目令牌为锚点，按「占用行带 / 占用列带」区分槽位；
    同带内重复的锚点视为同一槽位的多字段，不会误拆。
    """
    cells: list[tuple[int, int]] = []
    tokens: dict[str, list[tuple[int, int]]] = {}
    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell, MergedCell) or not isinstance(cell.value, str):
                continue
            if "{i_" not in cell.value:
                continue
            position = (cell.row, cell.column)
            cells.append(position)
            for token in ITEM_TOKEN_RE.findall(cell.value):
                tokens.setdefault(token, []).append(position)
    if not cells:
        return []

    used_rows, used_cols = _content_lines(sheet)
    row_bands = _line_bands(used_rows)
    col_bands = _line_bands(used_cols)
    anchor_token = max(tokens, key=lambda name: len(tokens[name]))
    anchor_groups: dict[tuple[int, int], tuple[int, int]] = {}
    for row, col in tokens[anchor_token]:
        anchor_groups.setdefault((row_bands.get(row, -1), col_bands.get(col, -1)), (row, col))
    if len(anchor_groups) <= 1:
        return [cells]

    anchors = list(anchor_groups.values())
    groups: list[list[tuple[int, int]]] = [[] for _ in anchors]
    key_to_slot = {key: index for index, key in enumerate(anchor_groups)}
    for row, col in cells:
        key = (row_bands.get(row, -1), col_bands.get(col, -1))
        slot = key_to_slot.get(key)
        if slot is None:
            slot = min(
                range(len(anchors)),
                key=lambda i: (anchors[i][0] - row) ** 2 + (anchors[i][1] - col) ** 2,
            )
        groups[slot].append((row, col))
    return groups


def _fill_cells(sheet, cells: list[tuple[int, int]], values: dict[str, str]) -> None:
    for row, col in cells:
        cell = sheet.cell(row=row, column=col)
        if isinstance(cell, MergedCell) or not isinstance(cell.value, str):
            continue
        text = cell.value
        for key, value in values.items():
            text = text.replace(key, value)
        if text != cell.value:
            _assign_text(cell, text)


def _insert_like_rows(sheet, source_row: int, count: int) -> None:
    """在模板行后复制 count 行（含样式、行高与横向合并），供列表式扩容。"""
    if count <= 0:
        return
    sheet.insert_rows(source_row + 1, count)
    max_col = sheet.max_column
    height = sheet.row_dimensions[source_row].height
    row_merges = [
        rng for rng in sheet.merged_cells.ranges
        if rng.min_row == source_row and rng.max_row == source_row
    ]
    for step in range(1, count + 1):
        target = source_row + step
        if height is not None:
            sheet.row_dimensions[target].height = height
        for col in range(1, max_col + 1):
            src = sheet.cell(row=source_row, column=col)
            dst = sheet.cell(row=target, column=col)
            if isinstance(dst, MergedCell):
                continue
            if src.data_type == "f":
                dst.value = src.value
            else:
                _assign_value(dst, src.value)
            dst.font = copy(src.font)
            dst.fill = copy(src.fill)
            dst.border = copy(src.border)
            dst.alignment = copy(src.alignment)
            dst.protection = copy(src.protection)
            dst.number_format = src.number_format
        for rng in row_merges:
            sheet.merge_cells(
                start_row=target, start_column=rng.min_col,
                end_row=target, end_column=rng.max_col,
            )


def fill_xlsx_docform(path: Path, header_values: dict[str, str],
                      items: list[dict[str, str]],
                      reserve_policy: str = "keep") -> bytes:
    """按条目令牌填充稿件集合 XLSX 模板，保留字体/边框/填充/行高/合并单元格。

    单条令牌行 / 连续同版式多行 → 列表式：一篇一行，按 keep/trim 处理预留行。
    单区域多行不同版式 → 表单式：一篇一张工作表。
    同表多区域（槽位）→ 按篇填槽位，一张表放多篇，超出时复制整表。
    """
    workbook = load_workbook(path)
    sheet = workbook.worksheets[0]
    slots = _slot_cells(sheet)

    if len(slots) > 1:
        # 多槽位模板（如 A5 对切）：一张表放多篇，超出时按页复制整表。
        pages = max((len(items) + len(slots) - 1) // len(slots), 1)
        sheets = [sheet]
        sheets.extend(workbook.copy_worksheet(sheet) for _ in range(pages - 1))
        blank = {key: "" for key in DOCFORM_ITEM_TOKENS}
        for page, target in enumerate(sheets):
            _fill_sheet_tokens(target, header_values)
            for slot, cell_group in enumerate(slots):
                item_index = page * len(slots) + slot
                values = items[item_index] if item_index < len(items) else blank
                _fill_cells(target, cell_group, values)
            target.title = "审播单%d" % (page + 1)
        stream = io.BytesIO()
        workbook.save(stream)
        return stream.getvalue()

    marker_rows = _token_rows(sheet)
    if is_list_rows(marker_rows, lambda row: _row_signature(sheet, row)):
        # 列表式预留行：每个预留行放一篇；按策略保留空行或删行，不复制整表。
        _fill_sheet_tokens(sheet, header_values)
        reserve = len(marker_rows)
        need = max(len(items), reserve) if reserve_policy == "keep" else len(items)
        if need > reserve:
            _insert_like_rows(sheet, marker_rows[-1], need - reserve)
        elif need < reserve:
            sheet.delete_rows(marker_rows[0] + need, reserve - need)
        blank = {key: "" for key in DOCFORM_ITEM_TOKENS}
        columns = list(range(1, sheet.max_column + 1))
        for index in range(need):
            row = marker_rows[0] + index
            if index < len(items):
                values = items[index]
            else:
                values = dict(blank)
                if "{i_seq}" in values:
                    values["{i_seq}"] = str(index + 1)
            _fill_cells(sheet, [(row, col) for col in columns], values)
        stream = io.BytesIO()
        workbook.save(stream)
        return stream.getvalue()

    if len(marker_rows) > 1:
        # 表单式模板：一篇一张工作表，整表替换，天然保留合并与版式。
        sheets = [sheet]
        sheets.extend(workbook.copy_worksheet(sheet) for _ in range(max(len(items) - 1, 0)))
        for index, target in enumerate(sheets):
            values = dict(header_values)
            if index < len(items):
                values.update(items[index])
            _fill_sheet_tokens(target, values)
            target.title = "审播单%d" % (index + 1)
        stream = io.BytesIO()
        workbook.save(stream)
        return stream.getvalue()

    _fill_sheet_tokens(sheet, header_values)
    if not marker_rows:
        stream = io.BytesIO()
        workbook.save(stream)
        return stream.getvalue()

    marker = marker_rows[0]
    max_col = sheet.max_column
    templates = [sheet.cell(row=marker, column=c).value for c in range(1, max_col + 1)]
    template_formulas = [
        _template_formula(sheet.cell(row=marker, column=c))
        for c in range(1, max_col + 1)
    ]
    styles = []
    for c in range(1, max_col + 1):
        cell = sheet.cell(row=marker, column=c)
        styles.append({
            "font": copy(cell.font),
            "fill": copy(cell.fill),
            "border": copy(cell.border),
            "alignment": copy(cell.alignment),
            "number_format": cell.number_format,
        })
    height = sheet.row_dimensions[marker].height
    marker_merges = [
        (rng.min_col, rng.max_col)
        for rng in sheet.merged_cells.ranges
        if rng.min_row == marker and rng.max_row == marker
    ]

    need = max(len(items), 1)
    if need > 1:
        sheet.insert_rows(marker + 1, need - 1)
        for row in range(marker + 1, marker + need):
            for min_col, max_col in marker_merges:
                sheet.merge_cells(
                    start_row=row, start_column=min_col, end_row=row, end_column=max_col)
    blank = {key: "" for key in DOCFORM_ITEM_TOKENS}

    for index in range(need):
        row = marker + index
        values = items[index] if index < len(items) else blank
        if height:
            sheet.row_dimensions[row].height = height
        for c in range(1, max_col + 1):
            cell = sheet.cell(row=row, column=c)
            if isinstance(cell, MergedCell):
                continue
            template_value = templates[c - 1]
            if isinstance(template_value, str):
                text = template_value
                for key, value in values.items():
                    text = text.replace(key, value)
                if template_formulas[c - 1]:
                    cell.value = text
                else:
                    _assign_text(cell, text)
            else:
                cell.value = template_value
            style = styles[c - 1]
            cell.font = copy(style["font"])
            cell.fill = copy(style["fill"])
            cell.border = copy(style["border"])
            cell.alignment = copy(style["alignment"])
            cell.number_format = style["number_format"]

    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()
