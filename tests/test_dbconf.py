"""dbconf 组迁入：env 别名 / .env 加载（unit）与索引体检（realdata）。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from oa.settings import _engine_db_conf


@pytest.mark.unit
def test_mysql_password_alias_and_env_priority(monkeypatch):
    for key in list(os.environ):
        if key.startswith("MYSQL_") or key == "OA_DB_CONFIG":
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OA_DEBUG", "1")
    monkeypatch.setenv("MYSQL_PASSWORD", "alias-pass")
    monkeypatch.setenv("MYSQL_HOST", "conf-test-host")
    conf = _engine_db_conf()
    assert conf["password"] == "alias-pass", "PASSWORD 别名未生效"
    assert conf["host"] == "conf-test-host", "env 应优先于 toml/默认"
    assert conf["_sources"]["password"] == "env"
    assert conf["_sources"]["host"] == "env"


@pytest.mark.unit
def test_mysql_pass_fallback_and_priority(monkeypatch):
    for key in list(os.environ):
        if key.startswith("MYSQL_") or key == "OA_DB_CONFIG":
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OA_DEBUG", "1")
    monkeypatch.setenv("MYSQL_PASS", "legacy-pass")
    assert _engine_db_conf()["password"] == "legacy-pass", "旧写法 MYSQL_PASS 未生效"
    monkeypatch.setenv("MYSQL_PASSWORD", "new-pass")
    assert _engine_db_conf()["password"] == "new-pass", "PASSWORD 应优先于 PASS"


@pytest.mark.unit
def test_manage_load_dotenv(monkeypatch):
    """支持 export/引号/注释，且不覆盖已有变量。"""
    import manage

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / ".env"
        path.write_text("\n".join([
            "# comment",
            "export OA_T_A=yes",
            "OA_T_B='quoted'",
            "OA_T_KEEP=from-file",
            "",
        ]), encoding="utf-8")
        monkeypatch.setenv("OA_T_KEEP", "from-shell")
        manage._load_dotenv(str(path))
        assert os.environ.get("OA_T_A") == "yes", "export 前缀未解析"
        assert os.environ.get("OA_T_B") == "quoted", "引号未剥离"
        assert os.environ.get("OA_T_KEEP") == "from-shell", "不得覆盖已有变量"


@pytest.mark.realdata
def test_critical_indexes_present(admin_client):
    """关键查询路径的索引必须齐备（全表扫描 2 万行时单查约 200ms）。"""
    env = dict(os.environ, DJANGO_SETTINGS_MODULE="oa.settings_postgres")
    result = subprocess.run(
        [sys.executable, "manage.py", "dbindex", "--check"],
        capture_output=True, text=True, env=env,
    )
    assert result.returncode == 0, "索引体检失败：%s" % (
        (result.stdout or result.stderr).strip()[-300:]
    )
