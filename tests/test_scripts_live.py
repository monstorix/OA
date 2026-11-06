"""运行实例脚本纳入 pytest：浏览器 e2e 与报告型 ops 脚本。

这些脚本原本自带 runserver / 探测逻辑，这里以子进程方式调用，避免与
pytest-django 的 settings 生命周期互相干扰；默认不执行，需显式选 marker。
部署后静态资源/健康探测已原生迁入 test_deploy_probe.py。

    pytest -m e2e      # 需要 playwright + chromium + 可访问真实库
    pytest -m ops      # 报告型脚本（django_audit）
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(script: str, *args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        [sys.executable, script, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    detail = (proc.stdout[-1500:] + proc.stderr[-1500:]).strip()
    assert proc.returncode == 0, "%s 退出码 %s\n%s" % (
        script, proc.returncode, detail or "（无输出）")
    return proc


def _has_playwright() -> bool:
    return importlib.util.find_spec("playwright") is not None


@pytest.mark.e2e
@pytest.mark.parametrize(
    "script",
    ["tools/ui_check.py", "tools/a11y_audit.py", "tools/ux_probe.py"],
)
def test_browser_scripts(script):
    if not _has_playwright():
        pytest.skip("未安装 playwright；pip install playwright && playwright install chromium")
    _run(script)


@pytest.mark.ops
def test_django_audit_report():
    """报告型脚本：只要求可执行、无异常退出，不设数量门槛。"""
    _run("tools/django_audit.py")
