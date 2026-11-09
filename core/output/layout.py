"""模板版式识别：行签名与连续同签名判定。

DOCX 表格与 XLSX 工作表共用同一套规则理解模板如何承载条目：

- 连续多行且每行条目令牌排布相同 → 列表式，一行一项；
- 只有一行 → 行克隆（列表式的单行特例）；
- 多行版式不同 → 一篇一版式（表单式），DOCX 再按空行/空列分槽位。

签名只比令牌位置与内容，不比令牌周围的固定文字，避免行号等模板文字造成误判。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

Signature = tuple


def row_signature(cells: Iterable[tuple[int, Sequence[str]]]) -> Signature:
    """由 (位置, 令牌) 对生成行签名：按位置排序，令牌顺序保持调用方给定值。"""
    return tuple(
        (position, tuple(tokens))
        for position, tokens in sorted(cells, key=lambda item: item[0])
        if tokens
    )


def is_list_rows(rows: Sequence[int], signature_for_row: Callable[[int], Signature]) -> bool:
    """连续多行、每行签名相同且非空 → 列表式预留区（每行承载一条/一篇）。"""
    if len(rows) < 2:
        return False
    if rows[-1] - rows[0] + 1 != len(rows):
        return False
    first = signature_for_row(rows[0])
    return bool(first) and all(signature_for_row(row) == first for row in rows[1:])
