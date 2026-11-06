"""静态门禁脚本纳入 pytest：文档一致性与静态引用。

两者原本是独立脚本；断言逻辑保持原样，只是由 pytest 统一收集与报告。
"""

from __future__ import annotations

import pytest

from tools import audit_wiring, check_static, doc_check, fe_audit

pytestmark = pytest.mark.unit


def test_handover_documents_are_consistent():
    assert doc_check.main([]) == 0


def test_static_references_all_exist():
    assert check_static.main() == 0


def test_frontend_bs6_gate():
    """BS5/Bulma 残留、幽灵 CSS 令牌等硬红线。"""
    assert fe_audit.main() == 0


def test_form_wiring_report_complete(capsys):
    """接线报告是人工复核项，不设「零断线」硬门槛；只校验两段输出完整。"""
    assert audit_wiring.main() == 0
    out = capsys.readouterr().out
    assert "=== 模板提交的字段 ===" in out
    assert "=== 视图读取、但任何模板都未提交（疑似断线）===" in out
