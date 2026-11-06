"""静态门禁脚本纳入 pytest：文档一致性与静态引用。

两者原本是独立脚本；断言逻辑保持原样，只是由 pytest 统一收集与报告。
"""

from __future__ import annotations

import pytest

from tools import check_static, doc_check

pytestmark = pytest.mark.unit


def test_handover_documents_are_consistent():
    assert doc_check.main([]) == 0


def test_static_references_all_exist():
    assert check_static.main() == 0
