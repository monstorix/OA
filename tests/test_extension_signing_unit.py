"""扩展签名配置纯逻辑测试：凭据来源、权限校验、脱敏与状态摘要。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import threading
import types
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


def test_web_ext_submit_mode_skips_approval_wait(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    package = _package_bytes()
    config = extension_signing.SigningConfig(
        api_key="test-key", api_secret="test-secret",
        timeout_seconds=45, web_ext_bin="/usr/bin/web-ext",
        cache_dir=cache_dir,
    )
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = list(command)
        captured["timeout"] = kwargs["timeout"]
        return types.SimpleNamespace(
            returncode=0,
            stdout="Waiting for approval and download of signed XPI skipped.",
            stderr="",
        )

    monkeypatch.setattr(extension_signing.subprocess, "run", fake_run)
    result = extension_signing._run_web_ext(
        config, package, approval_timeout=0, allow_pending=True
    )
    assert result is None
    command = captured["command"]
    idx = command.index("--approval-timeout")
    assert command[idx + 1] == "0"
    # 提交模式只等待验证阶段（45 秒）+ 收尾余量，不再叠加审批等待。
    assert captured["timeout"] == 45 + 30
    with pytest.raises(extension_signing.SigningError, match="未生成签名"):
        extension_signing._run_web_ext(
            config, package, approval_timeout=0, allow_pending=False
        )


def test_prepare_download_submits_pending_and_status_recovers(tmp_path, monkeypatch):
    cache_dir = _configure_amo_env(monkeypatch, tmp_path)
    package = _package_bytes()
    signed = _signed_package(package)
    calls = []

    def fake_run(command, **kwargs):
        calls.append((list(command), kwargs["timeout"]))
        return types.SimpleNamespace(
            returncode=0,
            stdout="Waiting for approval and download of signed XPI skipped.",
            stderr="",
        )

    monkeypatch.setattr(extension_signing.subprocess, "run", fake_run)
    result = extension_signing.prepare_firefox_download(package)
    assert result["state"] == "pending"
    assert len(calls) == 1
    command, timeout = calls[0]
    idx = command.index("--approval-timeout")
    assert command[idx + 1] == "0"
    assert timeout == 10 + 30
    assert len(list(cache_dir.glob("*.pending.json"))) == 1
    assert not list(cache_dir.glob("*.xpi"))

    monkeypatch.setattr(
        extension_signing, "_amo_signature_state",
        lambda *args, **kwargs: {"state": "pending"},
    )
    status = extension_signing.firefox_signing_status(package)
    assert status["state"] == "pending"
    assert "等待审核" in status["message"]

    monkeypatch.setattr(
        extension_signing, "_amo_signature_state",
        lambda *args, **kwargs: {"state": "signed", "data": signed},
    )
    status = extension_signing.firefox_signing_status(package)
    assert status["state"] == "signed" and status["cached"] is False
    assert list(cache_dir.glob("*.xpi"))
    assert not list(cache_dir.glob("*.pending.json"))

    again = extension_signing.prepare_firefox_download(package)
    assert again["state"] == "signed"
    assert again["cached"] is True and again["data"] == signed
    assert len(calls) == 1


def _package_bytes(version: str = "3.1.0", hosts: list[str] | None = None) -> bytes:
    manifest = {
        "manifest_version": 3,
        "name": "OA test extension",
        "version": version,
        "browser_specific_settings": {
            "gecko": {"id": "oa-content-bridge@test.example"}
        },
        "host_permissions": hosts or ["https://oa.example/*", "https://mp.weixin.qq.com/*"],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("background.js", "console.log('oa');")
    return buffer.getvalue()


def _signed_package(package_bytes: bytes) -> bytes:
    entries = {}
    with zipfile.ZipFile(io.BytesIO(package_bytes)) as source:
        for name in source.namelist():
            entries[name] = source.read(name)
    entries["META-INF/cose.sig"] = b"signed-by-fake-amo"
    entries["META-INF/manifest.mf"] = b"Manifest-Version: 1.0"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _fake_amo_server(signed_xpi: bytes, *, version: str = "3.1.0", status: str = "public"):
    state = {"requests": [], "auth_errors": [], "port": 0}
    addon_path = (
        "/api/v5/addons/addon/oa-content-bridge@test.example/versions/%s/" % version
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _check_auth(self) -> bool:
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("JWT "):
                state["auth_errors"].append("missing JWT")
                return False
            parts = auth.split(" ", 1)[1].split(".")
            try:
                if len(parts) != 3:
                    raise ValueError("malformed")
                signing_input = (".".join(parts[:2])).encode("ascii")
                expected = base64.urlsafe_b64encode(
                    hmac.new(b"test-secret", signing_input, hashlib.sha256).digest()
                ).rstrip(b"=").decode("ascii")
                if expected != parts[2]:
                    raise ValueError("signature mismatch")
                padded = parts[1] + "=" * (-len(parts[1]) % 4)
                payload = json.loads(base64.urlsafe_b64decode(padded))
                if payload.get("iss") != "user:test:key":
                    raise ValueError("issuer mismatch")
                if not payload.get("jti"):
                    raise ValueError("missing jti")
                if payload.get("exp", 0) - payload.get("iat", 0) > 300:
                    raise ValueError("exp too long")
            except Exception as exc:
                state["auth_errors"].append(str(exc))
                return False
            return True

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            state["requests"].append(path)
            if not self._check_auth():
                self.send_response(401)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path == urllib.parse.unquote(addon_path):
                body = json.dumps(
                    {
                        "version": version,
                        "channel": "unlisted",
                        "file": {
                            "status": status,
                            "url": "http://127.0.0.1:%d/signed.xpi" % state["port"],
                        },
                    }
                ).encode("utf-8")
            elif path == "/signed.xpi" and status == "public":
                body = signed_xpi
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state["port"] = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, state


def _configure_amo_env(monkeypatch, tmp_path):
    binary = _fake_bin(tmp_path)
    cache_dir = tmp_path / "sign-cache"
    monkeypatch.setenv("OA_AMO_API_KEY", "user:test:key")
    monkeypatch.setenv("OA_AMO_API_SECRET", "test-secret")
    monkeypatch.setenv("OA_WEB_EXT_BIN", str(binary))
    monkeypatch.setenv("OA_AMO_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("OA_AMO_TIMEOUT", "10")
    return cache_dir


def test_cache_dir_unwritable_fails_before_web_ext(tmp_path, monkeypatch):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    binary = _fake_bin(tmp_path)
    monkeypatch.setenv("OA_AMO_API_KEY", "user:test:key")
    monkeypatch.setenv("OA_AMO_API_SECRET", "test-secret")
    monkeypatch.setenv("OA_WEB_EXT_BIN", str(binary))
    monkeypatch.setenv("OA_AMO_CACHE_DIR", str(blocker / "cache"))
    called = []
    monkeypatch.setattr(
        extension_signing.subprocess,
        "run",
        lambda *args, **kwargs: called.append(args),
    )
    with pytest.raises(extension_signing.SigningError, match="缓存目录"):
        extension_signing.sign_firefox_package(_package_bytes())
    assert called == []

    cache_dir = tmp_path / "probe-cache"
    monkeypatch.setattr(
        extension_signing.tempfile,
        "mkstemp",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            PermissionError(13, "Permission denied")
        ),
    )
    with pytest.raises(extension_signing.SigningError, match="不可写"):
        extension_signing._ensure_cache_dir(cache_dir)


def test_amo_jwt_version_segment_and_package_match():
    token = extension_signing._amo_jwt("user:1:2", "secret")
    header, payload, signature = token.split(".")
    decode = lambda part: json.loads(
        base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    )
    assert decode(header) == {"alg": "HS256", "typ": "JWT"}
    claims = decode(payload)
    assert claims["iss"] == "user:1:2" and claims["jti"]
    assert 0 < claims["exp"] - claims["iat"] <= 300
    expected = base64.urlsafe_b64encode(
        hmac.new(
            b"secret",
            ("%s.%s" % (header, payload)).encode("ascii"),
            hashlib.sha256,
        ).digest()
    ).rstrip(b"=").decode("ascii")
    assert signature == expected

    assert extension_signing._amo_version_segment("3.1.0") == "3.1.0"
    assert extension_signing._amo_version_segment("2") == "v2"

    package = _package_bytes()
    signed = _signed_package(package)
    assert extension_signing._matches_package(package, signed)
    assert not extension_signing._matches_package(
        _package_bytes(hosts=["https://other.example/*"]), signed
    )
    assert not extension_signing._matches_package(
        _package_bytes(version="3.2.0"), signed
    )
    # AMO 追加清单字段仍可匹配，但原有字段值不允许变化。
    with zipfile.ZipFile(io.BytesIO(signed)) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(entries["manifest.json"])
    manifest["browser_specific_settings"]["gecko"]["update_url"] = "https://example.invalid/"
    entries["manifest.json"] = json.dumps(manifest).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    assert extension_signing._matches_package(package, buffer.getvalue())


def test_recover_pending_version_does_not_submit_again(tmp_path, monkeypatch):
    config = extension_signing.SigningConfig(
        api_key="k", api_secret="s", timeout_seconds=0, cache_dir=tmp_path
    )
    monkeypatch.setattr(
        extension_signing,
        "_lookup_amo_version",
        lambda *args: {
            "version": "3.1.0",
            "channel": "unlisted",
            "file": {"status": "unreviewed"},
        },
    )
    with pytest.raises(extension_signing.SigningError, match="尚未完成签名"):
        extension_signing._recover_signed_xpi(config, _package_bytes())


def test_duplicate_version_recovers_existing_signed_xpi_and_caches(tmp_path, monkeypatch):
    package = _package_bytes()
    signed = _signed_package(package)
    server, thread, state = _fake_amo_server(signed)
    cache_dir = _configure_amo_env(monkeypatch, tmp_path)
    monkeypatch.setattr(
        extension_signing,
        "AMO_API_BASE",
        "http://127.0.0.1:%d/api/v5/" % state["port"],
    )
    calls = []

    def duplicate_web_ext(command, **kwargs):
        calls.append(list(command))
        return types.SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="Version 3.1.0 already exists",
        )

    monkeypatch.setattr(extension_signing.subprocess, "run", duplicate_web_ext)
    try:
        result = extension_signing.sign_firefox_package(package)
        assert result["data"] == signed and result["cached"] is False
        assert len(calls) == 1
        assert state["auth_errors"] == []
        assert state["requests"] == [
            "/api/v5/addons/addon/oa-content-bridge@test.example/versions/3.1.0/",
            "/signed.xpi",
        ]
        assert not list(cache_dir.glob("*.pending.json"))
        cached = list(cache_dir.glob("*.xpi"))
        assert len(cached) == 1 and cached[0].read_bytes() == signed

        again = extension_signing.sign_firefox_package(package)
        assert again["data"] == signed and again["cached"] is True
        assert len(calls) == 1
        assert len(state["requests"]) == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_pending_marker_recovers_from_amo_without_resubmitting(tmp_path, monkeypatch):
    package = _package_bytes()
    signed = _signed_package(package)
    server, thread, state = _fake_amo_server(signed)
    cache_dir = _configure_amo_env(monkeypatch, tmp_path)
    monkeypatch.setattr(
        extension_signing,
        "AMO_API_BASE",
        "http://127.0.0.1:%d/api/v5/" % state["port"],
    )
    calls = []

    def failing_web_ext(command, **kwargs):
        calls.append(list(command))
        if len(calls) > 1:
            pytest.fail("存在待签名标记时不应再次调用 web-ext 提交")
        return types.SimpleNamespace(
            returncode=1, stdout="", stderr="Validation: timeout exceeded."
        )

    monkeypatch.setattr(extension_signing.subprocess, "run", failing_web_ext)
    try:
        with pytest.raises(extension_signing.SigningError, match="Mozilla 签名失败"):
            extension_signing.sign_firefox_package(package)
        assert len(calls) == 1
        assert len(list(cache_dir.glob("*.pending.json"))) == 1
        assert not list(cache_dir.glob("*.xpi"))

        recovered = extension_signing.sign_firefox_package(package)
        assert recovered["data"] == signed and recovered["cached"] is False
        assert len(calls) == 1
        assert state["auth_errors"] == []
        assert not list(cache_dir.glob("*.pending.json"))
        assert list(cache_dir.glob("*.xpi"))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_amo_url_validation_rejects_external_http_and_userinfo(monkeypatch):
    monkeypatch.setattr(
        extension_signing,
        "AMO_API_BASE",
        "https://addons.mozilla.org/api/v5/",
    )
    ok = "https://addons.mozilla.org/api/v5/addons/addon/a@b/versions/1.0/"
    assert extension_signing._validate_amo_url(ok) == ok
    bad_urls = (
        "http://addons.mozilla.org/api/v5/x",
        "https://evil.example/api/v5/x",
        "https://addons.mozilla.org.evil.example/x",
        "https://user:pass@addons.mozilla.org/x",
        "https://addons.mozilla.org:8443/x",
    )
    for url in bad_urls:
        with pytest.raises(extension_signing.SigningError, match="AMO"):
            extension_signing._validate_amo_url(url)
    config = extension_signing.SigningConfig(
        api_key="k", api_secret="s", timeout_seconds=1,
    )
    with pytest.raises(extension_signing.SigningError, match="AMO"):
        extension_signing._amo_get(config, "https://evil.example/x")


def test_signed_xpi_requires_signature_and_manifest_markers():
    package = _package_bytes()
    assert extension_signing._is_signed_xpi(_signed_package(package))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", "{}")
        archive.writestr("META-INF/random.txt", "not a signature")
    assert not extension_signing._is_signed_xpi(buffer.getvalue())


def test_extract_package_rejects_zip_bomb(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", "{}")
        archive.writestr("big.js", b"0" * (2 * 1024 * 1024))
    with pytest.raises(extension_signing.SigningError, match="扩展包"):
        extension_signing._extract_package(buffer.getvalue(), tmp_path / "src")
