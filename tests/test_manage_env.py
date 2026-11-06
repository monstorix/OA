"""manage.py 的服务环境自动发现（不依赖真实 systemd / 生产服务名）。

生产服务名可能是 `nptvdoc` 等自定义名，这里验证按目录匹配而不是按名字猜。
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


@pytest.fixture
def manage():
    path = Path(__file__).resolve().parents[1] / "manage.py"
    spec = importlib.util.spec_from_file_location("oa_manage", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _unit(directory: Path, name: str, body: str) -> None:
    (directory / f"{name}.service").write_text(body.strip() + "\n", encoding="utf-8")


def test_parse_unit_supports_working_dir_and_env_file(manage):
    lines = [
        "WorkingDirectory=/srv/oa",
        "EnvironmentFile=-/srv/oa/.env",
        'Environment="OA_PG_DATABASE=oa_prod_final" OA_DEBUG=0',
    ]
    working_dir, env_files, env_pairs = manage._parse_unit(lines)
    assert working_dir == "/srv/oa"
    assert env_files == ["/srv/oa/.env"]
    assert "OA_PG_DATABASE=oa_prod_final" in env_pairs


def test_discovers_unit_by_project_dir_not_service_name(manage, monkeypatch, tmp_path):
    """服务叫 nptvdoc，只要 WorkingDirectory 指向项目就必须被选中。"""
    units = tmp_path / "units"
    units.mkdir()
    _unit(units, "nptvdoc", f"""[Service]
WorkingDirectory={tmp_path}
Environment="OA_PG_DATABASE=oa_prod_final"
""")
    _unit(units, "oa", """[Service]
WorkingDirectory=/srv/other
Environment="OA_PG_DATABASE=wrong_db"
""")

    monkeypatch.setattr(manage, "PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(manage, "UNIT_DIRS", (str(units),))
    monkeypatch.setattr(manage, "_load_dotenv", lambda path="": None)
    monkeypatch.delenv("OA_PG_DATABASE", raising=False)

    source = manage._sync_unit_env("")
    assert source == "systemd 单元 nptvdoc", "应按目录匹配，而不是优先名字像 oa 的服务"
    assert os.environ["OA_PG_DATABASE"] == "oa_prod_final"


def test_discovers_unit_by_env_file_inside_project(manage, monkeypatch, tmp_path):
    units = tmp_path / "units"
    units.mkdir()
    env_file = tmp_path / "nptvdoc.env"
    env_file.write_text("OA_PG_DATABASE=oa_prod_final\n", encoding="utf-8")
    _unit(units, "nptvdoc", f"""EnvironmentFile={env_file}
[Service]
""")

    monkeypatch.setattr(manage, "PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(manage, "UNIT_DIRS", (str(units),))
    monkeypatch.setattr(manage, "_load_dotenv", lambda path="": None)
    monkeypatch.delenv("OA_PG_DATABASE", raising=False)

    assert manage._sync_unit_env("") == "systemd 单元 nptvdoc"


def test_multiple_candidates_refuse_to_guess(manage, monkeypatch, tmp_path, capsys):
    units = tmp_path / "units"
    units.mkdir()
    for name in ("nptvdoc", "oa"):
        _unit(units, name, f"""WorkingDirectory={tmp_path}
[Service]
""")

    monkeypatch.setattr(manage, "PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(manage, "UNIT_DIRS", (str(units),))
    monkeypatch.setattr(manage, "_load_dotenv", lambda path="": None)

    assert manage._sync_unit_env("") == "", "多个候选时不能静默选一个"
    assert "多个 systemd 单元" in capsys.readouterr().err


def test_explicit_unit_still_requires_project_match(manage, monkeypatch, tmp_path, capsys):
    """显式指定也不能把同机上无关服务的环境塞进来。"""
    units = tmp_path / "units"
    units.mkdir()
    _unit(units, "nptvdoc", """WorkingDirectory=/srv/elsewhere
Environment="OA_PG_DATABASE=oa_prod_final"
""")

    monkeypatch.setattr(manage, "PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(manage, "UNIT_DIRS", (str(units),))
    monkeypatch.setattr(manage, "_load_dotenv", lambda path="": None)
    monkeypatch.delenv("OA_PG_DATABASE", raising=False)

    assert manage._sync_unit_env("nptvdoc") == ""
    assert "不属于" in capsys.readouterr().err
    assert "OA_PG_DATABASE" not in os.environ


def test_explicit_unit_inside_project(manage, monkeypatch, tmp_path, capsys):
    units = tmp_path / "units"
    units.mkdir()
    _unit(units, "nptvdoc", f"""WorkingDirectory={tmp_path}
Environment="OA_PG_DATABASE=oa_prod_final"
""")

    monkeypatch.setattr(manage, "PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(manage, "UNIT_DIRS", (str(units),))
    monkeypatch.setattr(manage, "_load_dotenv", lambda path="": None)
    monkeypatch.delenv("OA_PG_DATABASE", raising=False)

    assert manage._sync_unit_env("nptvdoc") == "systemd 单元 nptvdoc"
    assert os.environ["OA_PG_DATABASE"] == "oa_prod_final"

    assert manage._sync_unit_env("missing") == ""
    assert "未找到 systemd 单元 missing" in capsys.readouterr().err
