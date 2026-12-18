"""静态门禁脚本纳入 pytest：安装与迁移引导已改为 CLI 子命令。

前端 BS6 硬红线见 test_frontend_bs6.py；表单接线与 JS 选择器见 test_form_wiring.py；
Django 原生能力盘点见 test_django_audit.py。
"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.unit


def test_cli_wizard_commands_exist():
    """安装与迁移引导已改为 manage.py 子命令，前端不再提供这两个页面。"""
    from pathlib import Path

    commands = Path(__file__).resolve().parent.parent / "core" / "management" / "commands"
    for name in ("install.py", "migrate_guide.py"):
        assert (commands / name).exists(), "缺少命令 %s" % name


def test_target_helper_local_preserves_env_and_test_takes_over(monkeypatch, tmp_path):
    """local 沿用当前环境；test/prod 清理 OA_PG_* 并指向对应 TOML。"""
    from tools import _target

    monkeypatch.setenv("OA_PG_CONFIG", "/keep.toml")
    monkeypatch.setenv("OA_PG_DATABASE", "keepdb")
    monkeypatch.delenv("DJANGO_SETTINGS_MODULE", raising=False)
    label, path, conf, forced = _target.prepare_target("local")
    assert (label, path, conf, forced) == ("local", None, {}, False)
    assert os.environ["OA_PG_CONFIG"] == "/keep.toml"
    assert os.environ["OA_PG_DATABASE"] == "keepdb"

    root = tmp_path
    config = root / "config" / "postgres.test.toml"
    config.parent.mkdir(parents=True)
    config.write_text(
        '[postgres]\ndatabase = "oa_rehearsal"\nuser = "oa"\n', encoding="utf-8")
    label, path, conf, forced = _target.prepare_target("test", root=root)
    assert (label, path, forced) == ("test", config, True)
    assert conf["database"] == "oa_rehearsal"
    assert os.environ["OA_PG_CONFIG"] == str(config)
    assert os.environ["DJANGO_SETTINGS_MODULE"] == "oa.settings_postgres"
    assert "OA_PG_DATABASE" not in os.environ

    with pytest.raises(SystemExit) as exc:
        _target.prepare_target("test", root=tmp_path / "missing")
    assert "postgres.test.toml" in str(exc.value)


def test_regress_parser_keeps_legacy_cli_and_adds_target(monkeypatch):
    from tools import regress

    parser = regress.build_parser()
    parsed = parser.parse_args(["frontend", "--target", "test"])
    assert parsed.groups == ["frontend"] and parsed.target == "test"
    parsed = parser.parse_args(["-v"])
    assert parsed.groups == [] and parsed.target == "local"
    assert regress.main(["--list"]) == 0

    monkeypatch.setenv("REGRESS_SETTINGS", "custom.settings")
    assert regress._real_settings(forced=False) == "custom.settings"
    assert regress._real_settings(forced=True) == "oa.settings_postgres"
