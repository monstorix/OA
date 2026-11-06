"""静态门禁脚本纳入 pytest：安装与迁移引导已改为 CLI 子命令。

前端 BS6 硬红线见 test_frontend_bs6.py；表单接线与 JS 选择器见 test_form_wiring.py；
Django 原生能力盘点见 test_django_audit.py。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


def test_cli_wizard_commands_exist():
    """安装与迁移引导已改为 manage.py 子命令，前端不再提供这两个页面。"""
    from pathlib import Path

    commands = Path(__file__).resolve().parent.parent / "core" / "management" / "commands"
    for name in ("install.py", "migrate_guide.py"):
        assert (commands / name).exists(), "缺少命令 %s" % name
