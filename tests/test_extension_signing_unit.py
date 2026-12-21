"""扩展签名配置纯逻辑测试：凭据来源、权限校验、脱敏与状态摘要。"""

from __future__ import annotations

import io
import os
import types
import zipfile

import pytest

from core import extension_signing

pytestmark = pytest.mark.unit

_AMO_ENV_KEYS = (
    "OA_AMO_API_KEY", "OA_AMO_API_SECRET", "OA_AMO_CONFIG", "OA_AMO_GECKO_ID",
    "OA_AMO_TIMEOUT", "OA_WEB_EXT_BIN", "OA_AMO_CACHE_DIR", "OA_AMO_API_PROXY",
    "WEB_EXT_API_KEY", "WEB_EXT_API_SECRET", "WEB_EXT_CHANNEL",
)


@pytest.fixture(autouse=True)
def _clean_amo_env(monkeypatch):
    for key in _AMO_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _fake_bin(tmp_path):
    path = tmp_path / "fake-web-ext"
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _write_config(tmp_path, *, mode=0o600, **amo) -> "object":
    lines = ["[amo]"]
    for key, value in amo.items():
        if isinstance(value, int):
            lines.append("%s = %d" % (key, value))
        else:
            lines.append('%s = "%s"' % (key, value))
    path = tmp_path / "amo.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(mode)
    return path


def test_unconfigured_default_is_not_an_error(monkeypatch, tmp_path):
    missing = tmp_path / "missing.toml"
    monkeypatch.setattr(extension_signing, "DEFAULT_CONFIG_PATH", missing)
    config, error = extension_signing.resolve_config()
    assert config is None and error == ""
    status = extension_signing.status()
    assert status["configured"] is False and status["error"] == ""
    assert status["cache_files"] == 0


def test_toml_config_load_requires_private_permissions_and_redacts_status(tmp_path, monkeypatch):
    binary = _fake_bin(tmp_path)
    cache_dir = tmp_path / "cache"
    path = _write_config(
        tmp_path,
        api_key="key-abc-123",
        api_secret="secret-xyz-456",
        gecko_id="oa-content-bridge@example.test",
        timeout_seconds=45,
        web_ext_bin=str(binary),
        cache_dir=str(cache_dir),
    )
    monkeypatch.setenv("OA_AMO_CONFIG", str(path))
    config, error = extension_signing.resolve_config()
    assert error == "" and config is not None
    assert config.source == "file" and config.config_path == str(path)
    assert config.gecko_id == "oa-content-bridge@example.test"
    assert config.timeout_seconds == 45
    assert config.web_ext_bin == str(binary)
    assert config.cache_dir == cache_dir
    # repr 与 status 均不能泄漏凭据
    assert "key-abc-123" not in repr(config) and "secret-xyz-456" not in repr(config)
    status = extension_signing.status("default@example.org")
    assert status["configured"] is True
    assert status["gecko_id"] == "oa-content-bridge@example.test"
    assert status["gecko_id_custom"] is True
    assert "key-abc-123" not in str(status) and "secret-xyz-456" not in str(status)

    # 组/其他用户可读 → 拒绝加载且不读取内容
    path.chmod(0o644)
    config2, error2 = extension_signing.resolve_config()
    assert config2 is None
    assert "权限过宽" in error2 and "chmod 600" in error2
    assert "key-abc-123" not in error2 and "secret-xyz-456" not in error2


def test_env_credentials_take_precedence_and_must_be_paired(tmp_path, monkeypatch):
    binary = _fake_bin(tmp_path)
    monkeypatch.setenv("OA_AMO_API_KEY", "env-key")
    config, error = extension_signing.resolve_config()
    assert config is None and "必须同时设置" in error

    monkeypatch.setenv("OA_AMO_API_SECRET", "env-secret")
    monkeypatch.setenv("OA_WEB_EXT_BIN", str(binary))
    monkeypatch.setenv("OA_AMO_CACHE_DIR", str(tmp_path / "env-cache"))
    monkeypatch.setenv("OA_AMO_GECKO_ID", "oa-content-bridge@env.example")
    config, error = extension_signing.resolve_config()
    assert error == "" and config is not None
    assert config.source == "env"
    assert config.api_key == "env-key" and config.api_secret == "env-secret"
    assert config.cache_dir == tmp_path / "env-cache"
    status = extension_signing.status("default@example.org")
    assert status["gecko_id"] == "oa-content-bridge@env.example"
    assert status["source_label"] == "环境变量"


def test_config_validation_rejects_bad_values(tmp_path, monkeypatch):
    binary = _fake_bin(tmp_path)
    base = {
        "api_key": "k", "api_secret": "s", "web_ext_bin": str(binary),
    }
    cases = [
        ({**base, "gecko_id": "not-an-id"}, "gecko_id"),
        ({**base, "timeout_seconds": 1}, "超时"),
        ({**base, "timeout_seconds": "abc"}, "超时"),
        ({"api_key": "k", "web_ext_bin": str(binary)}, "未填写完整"),
        ({**base, "api_proxy": "socks5://proxy"}, "api_proxy"),
        ({**base, "web_ext_bin": str(tmp_path / "missing-bin")}, "web-ext"),
    ]
    for index, (values, expected) in enumerate(cases):
        path = tmp_path / ("bad-%d.toml" % index)
        lines = ["[amo]"]
        for key, value in values.items():
            if isinstance(value, int):
                lines.append("%s = %d" % (key, value))
            else:
                lines.append('%s = "%s"' % (key, value))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        path.chmod(0o600)
        monkeypatch.setenv("OA_AMO_CONFIG", str(path))
        config, error = extension_signing.resolve_config()
        assert config is None
        assert expected in error


def test_default_gecko_id_reads_manifest():
    assert extension_signing.default_gecko_id() == "oa-content-bridge@internal.local"


def test_explicit_missing_config_path_is_reported(tmp_path, monkeypatch):
    missing = tmp_path / "no-such-amo.toml"
    monkeypatch.setenv("OA_AMO_CONFIG", str(missing))
    config, error = extension_signing.resolve_config()
    assert config is None
    assert "不存在" in error


def test_web_ext_command_env_flags_and_two_phase_subprocess_timeout(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("manifest.json", "{}")
    config = extension_signing.SigningConfig(
        api_key="test-key-should-stay-env",
        api_secret="test-secret-should-stay-env",
        timeout_seconds=45,
        web_ext_bin="/usr/bin/web-ext",
        cache_dir=cache_dir,
    )
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = list(command)
        captured["env"] = dict(kwargs["env"])
        captured["timeout"] = kwargs["timeout"]
        return types.SimpleNamespace(returncode=1, stdout="", stderr="mock failure")

    monkeypatch.setenv("WEB_EXT_CHANNEL", "listed")
    monkeypatch.setenv("WEB_EXT_UNRELATED", "x")
    monkeypatch.setattr(extension_signing.subprocess, "run", fake_run)

    with pytest.raises(extension_signing.SigningError, match="Mozilla 签名失败"):
        extension_signing._run_web_ext(config, package.getvalue())

    command = captured["command"]
    assert command[0] == "/usr/bin/web-ext" and command[1] == "sign"
    assert ["--channel", "unlisted"] == command[
        command.index("--channel"):command.index("--channel") + 2
    ]
    assert "--no-input" in command and "--no-config-discovery" in command
    assert "--timeout" in command and "--approval-timeout" in command
    assert "test-key-should-stay-env" not in " ".join(command)
    assert "test-secret-should-stay-env" not in " ".join(command)
    env = captured["env"]
    assert env["WEB_EXT_API_KEY"] == "test-key-should-stay-env"
    assert env["WEB_EXT_API_SECRET"] == "test-secret-should-stay-env"
    assert env["WEB_EXT_CHANNEL"] == "unlisted"
    assert "WEB_EXT_UNRELATED" not in env
    # 两阶段各 45 秒 + 30 秒收尾余量，避免提交后本地提前杀进程。
    assert captured["timeout"] == 45 * 2 + 30
