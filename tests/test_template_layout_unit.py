"""模板版式识别：行签名与连续同签名判定（DOCX / XLSX 共用）。"""

from __future__ import annotations

import pytest

from core.template_layout import is_list_rows, row_signature

pytestmark = pytest.mark.unit


def test_row_signature_orders_by_position_and_drops_empty_cells():
    signature = row_signature([(3, ("{i_title}",)), (1, ("{i_seq}",)), (2, ())])
    assert signature == ((1, ("{i_seq}",)), (3, ("{i_title}",)))


def test_list_rows_requires_contiguous_identical_signatures():
    layout = ((1, ("{i_seq}",)), (2, ("{i_title}",)))
    signatures = {2: layout, 3: layout, 4: layout}

    assert is_list_rows([2, 3, 4], signatures.get)
    assert not is_list_rows([2, 3, 5], signatures.get), "断行不是连续预留区"
    assert not is_list_rows([2], signatures.get), "单行不构成列表式"
    assert not is_list_rows([2, 3], lambda row: ()), "空签名不应视为列表式"


def test_list_rows_rejects_different_row_layouts():
    signatures = {
        2: ((1, ("{i_title}",)),),
        3: ((1, ("{i_reporter}",)),),
    }
    assert not is_list_rows([2, 3], signatures.get)
