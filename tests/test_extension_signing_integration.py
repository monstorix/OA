"""Firefox 扩展自动签名集成用例（伪 web-ext，不访问 Mozilla）：

覆盖下载触发签名、环境变量传凭据、产物缓存/并发文件、未签名兜底、
凭据权限校验、失败脱敏，以及指引页/站点设置状态展示。
"""

from __future__ import annotations

import json
import os
import sys
import zipfile
from io import BytesIO

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import extension_signing, rbac
from core.auth import populate_session
from core.models import OAUser

pytestmark = pytest.mark.integration

_AMO_ENV_KEYS = (
    "OA_AMO_API_KEY", "OA_AMO_API_SECRET", "OA_AMO_CONFIG", "OA_AMO_GECKO_ID",
    "OA_AMO_TIMEOUT", "OA_WEB_EXT_BIN", "OA_AMO_CACHE_DIR", "OA_AMO_API_PROXY",
    "WEB_EXT_API_KEY", "WEB_EXT_API_SECRET", "WEB_EXT_CHANNEL",
    "OA_TEST_LOG", "OA_TEST_FAIL", "OA_TEST_PENDING",
)

_FAKE_WEB_EXT = '''#!{python}
import json, os, pathlib, sys, zipfile

log_path = os.environ.get("OA_TEST_LOG")
argv = sys.argv[1:]
entry = {{
    "argv": argv,
    "key": os.environ.get("WEB_EXT_API_KEY"),
    "secret": os.environ.get("WEB_EXT_API_SECRET"),
    "channel": os.environ.get("WEB_EXT_CHANNEL"),
    "cwd": os.getcwd(),
}}
if log_path:
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\\n")

source_dir = artifacts_dir = ""
i = 0
while i < len(argv):
    if argv[i] == "--source-dir" and i + 1 < len(argv):
        source_dir = argv[i + 1]
        i += 2
        continue
    if argv[i] == "--artifacts-dir" and i + 1 < len(argv):
        artifacts_dir = argv[i + 1]
        i += 2
        continue
    i += 1

if os.environ.get("OA_TEST_FAIL"):
    sys.stderr.write(
        "fake failure key=" + os.environ.get("WEB_EXT_API_KEY", "")
        + " secret=" + os.environ.get("WEB_EXT_API_SECRET", "")
    )
    raise SystemExit(2)

if os.environ.get("OA_TEST_PENDING") == "1":
    sys.stdout.write("Waiting for approval and download of signed XPI skipped.")
    raise SystemExit(0)

source = pathlib.Path(source_dir)
artifacts = pathlib.Path(artifacts_dir)
artifacts.mkdir(parents=True, exist_ok=True)
target = artifacts / "oa_content_bridge-3.1.0-an+fx.xpi"
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
    for path in sorted(source.rglob("*")):
        if path.is_file():
            zf.write(path, path.relative_to(source).as_posix())
    zf.writestr("META-INF/cose.sig", b"signed-by-fake-amo")
    zf.writestr("META-INF/manifest.mf", b"Manifest-Version: 1.0")
sys.stdout.write("signed ok")
'''


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in _AMO_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _session_client(uid: int) -> Client:
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def _group(key: str, perms: set[str]) -> None:
    rbac.save_group(key, key, perms)
    rbac.bust_cache()


def _user_with(username: str, perms: set[str]) -> OAUser:
    _group("grp_" + username, perms)
    user = OAUser.objects.create(username=username)
    rbac.set_user_group(user.id, "grp_" + username)
    return user


def _fake_web_ext(tmp_path):
    path = tmp_path / "fake-web-ext"
    path.write_text(_FAKE_WEB_EXT.format(python=sys.executable), encoding="utf-8")
    path.chmod(0o755)
    return path


def _write_config(tmp_path, *, mode=0o600, **amo):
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


def _zip_info(data: bytes) -> tuple[set[str], dict]:
    with zipfile.ZipFile(BytesIO(data)) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
    return names, manifest


def _calls(log: "object") -> list[dict]:
    if not log.exists():
        return []
    return [
        json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_firefox_download_triggers_signing_cache_and_unsigned_fallback(db, tmp_path, monkeypatch):
    fake = _fake_web_ext(tmp_path)
    demo_user = _user_with("sign_dl", {"docs.export"})
    client = _session_client(demo_user.id)
    cache_dir = tmp_path / "sign-cache"
    log = tmp_path / "calls.jsonl"
    config = _write_config(
        tmp_path,
        api_key="fake-key-111",
        api_secret="fake-secret-222",
        gecko_id="oa-content-bridge@sign.example",
        timeout_seconds=30,
        web_ext_bin=str(fake),
        cache_dir=str(cache_dir),
    )
    monkeypatch.setenv("OA_AMO_CONFIG", str(config))
    monkeypatch.setenv("OA_TEST_LOG", str(log))

    url = reverse("publish_extension_download", args=["firefox"])
    first = client.get(url)
    assert first.status_code == 200, first.content
    assert first["Content-Type"] == "application/x-xpinstall"
    assert first["X-OA-Extension-Signed"] == "1"
    assert first["X-OA-Extension-Cached"] == "0"
    names, manifest = _zip_info(first.content)
    assert "META-INF/cose.sig" in names
    assert manifest["browser_specific_settings"]["gecko"]["id"] == "oa-content-bridge@sign.example"
    assert "http://localhost/*" in manifest["host_permissions"]

    calls = _calls(log)
    assert len(calls) == 1
    entry = calls[0]
    assert entry["key"] == "fake-key-111" and entry["secret"] == "fake-secret-222"
    assert entry["channel"] == "unlisted"
    argv = entry["argv"]
    assert "--no-config-discovery" in argv and "--no-input" in argv
    assert "--channel" in argv and "unlisted" in argv
    assert argv[argv.index("--approval-timeout") + 1] == "0"
    assert "fake-key-111" not in " ".join(argv)
    assert "fake-secret-222" not in " ".join(argv)
    assert str(cache_dir) in entry["cwd"]

    cache_files = list(cache_dir.glob("*.xpi"))
    assert len(cache_files) == 1
    assert cache_files[0].stat().st_mode & 0o777 == 0o600
    assert cache_dir.stat().st_mode & 0o777 == 0o700

    second = client.get(url)
    assert second.status_code == 200 and second.content == first.content
    assert second["X-OA-Extension-Signed"] == "1"
    assert second["X-OA-Extension-Cached"] == "1"
    assert len(_calls(log)) == 1, "第二次下载应命中缓存，不重复向 Mozilla 提交"

    unsigned = client.get(url + "?unsigned=1")
    assert unsigned.status_code == 200
    assert unsigned["X-OA-Extension-Signed"] == "0"
    assert "X-OA-Extension-Cached" not in unsigned
    names, manifest = _zip_info(unsigned.content)
    assert "META-INF/cose.sig" not in names
    assert manifest["browser_specific_settings"]["gecko"]["id"] == "oa-content-bridge@sign.example"
    # 同内容重复构建应字节一致，签名缓存键才不会随构建时间/文件 mtime 漂移
    assert client.get(url + "?unsigned=1").content == unsigned.content
    assert len(_calls(log)) == 1

    guide = client.get(reverse("publish_guide") + "?guide=1").content.decode("utf-8")
    assert "Firefox 版会自动申请签名" in guide
    assert "fake-key-111" not in guide and "fake-secret-222" not in guide

    _group("grp_site_signer", {"site.manage"})
    admin = OAUser.objects.create(username="sign_site_admin")
    rbac.set_user_group(admin.id, "grp_site_signer")
    site_html = _session_client(admin.id).get(
        reverse("site_settings") + "?tab=signing"
    ).content.decode("utf-8")
    assert "扩展签名（Firefox）" in site_html
    assert "已就绪" in site_html and "oa-content-bridge@sign.example" in site_html
    assert "OA_AMO_API_KEY" in site_html and "不在网页中填写" in site_html
    assert "fake-key-111" not in site_html and "fake-secret-222" not in site_html


def test_signing_permission_error_failure_sanitization_and_unconfigured(db, tmp_path, monkeypatch):
    fake = _fake_web_ext(tmp_path)
    user = _user_with("sign_err", {"docs.export"})
    client = _session_client(user.id)
    url = reverse("publish_extension_download", args=["firefox"])
    cache_dir = tmp_path / "sign-cache"
    log = tmp_path / "calls.jsonl"
    config = _write_config(
        tmp_path,
        mode=0o644,
        api_key="fake-key-333",
        api_secret="fake-secret-444",
        web_ext_bin=str(fake),
        cache_dir=str(cache_dir),
    )
    monkeypatch.setenv("OA_AMO_CONFIG", str(config))
    monkeypatch.setenv("OA_TEST_LOG", str(log))

    # 权限过宽：拒绝签名，给出错误页与未签名兜底，不调用 web-ext、不泄漏密钥
    denied = client.get(url)
    assert denied.status_code == 503
    body = denied.content.decode("utf-8")
    assert "权限过宽" in body and "chmod 600" in body
    assert "下载未签名版本" in body
    assert "fake-key-333" not in body and "fake-secret-444" not in body
    assert _calls(log) == []
    guide_error = client.get(reverse("publish_guide") + "?guide=1").content.decode("utf-8")
    assert "配置异常" in guide_error

    # 修正权限后模拟 Mozilla 失败：错误信息应脱敏
    config.chmod(0o600)
    monkeypatch.setenv("OA_TEST_FAIL", "1")
    failed = client.get(url)
    assert failed.status_code == 503
    failed_body = failed.content.decode("utf-8")
    assert "Mozilla 签名失败" in failed_body
    assert "***" in failed_body
    assert "fake-key-333" not in failed_body and "fake-secret-444" not in failed_body
    assert len(_calls(log)) == 1
    assert not list(cache_dir.glob("*.xpi"))

    # 未配置（默认位置不存在）：保持原行为，直接返回未签名 XPI
    monkeypatch.delenv("OA_TEST_FAIL")
    monkeypatch.delenv("OA_AMO_CONFIG")
    monkeypatch.setattr(extension_signing, "DEFAULT_CONFIG_PATH", tmp_path / "missing.toml")
    plain = client.get(url)
    assert plain.status_code == 200
    assert plain["X-OA-Extension-Signed"] == "0"
    names, _manifest = _zip_info(plain.content)
    assert "META-INF/cose.sig" not in names
    plain_guide = client.get(reverse("publish_guide") + "?guide=1").content.decode("utf-8")
    assert "Firefox 当前提供未签名版本" in plain_guide

    _group("grp_site_signer2", {"site.manage"})
    admin = OAUser.objects.create(username="sign_site_admin2")
    rbac.set_user_group(admin.id, "grp_site_signer2")
    site_html = _session_client(admin.id).get(
        reverse("site_settings") + "?tab=signing"
    ).content.decode("utf-8")
    assert "尚未启用 Firefox 自动签名" in site_html
    assert "config/amo.example.toml" in site_html


def test_firefox_download_returns_wait_page_and_status_recovers_signed(
    db, tmp_path, monkeypatch
):
    """AMO 审核排队时下载返回等待页而非 503；等待页状态接口回取签名包并缓存。"""
    fake = _fake_web_ext(tmp_path)
    user = _user_with("sign_wait", {"docs.export"})
    client = _session_client(user.id)
    cache_dir = tmp_path / "sign-cache"
    log = tmp_path / "calls.jsonl"
    config = _write_config(
        tmp_path,
        api_key="fake-key-777",
        api_secret="fake-secret-888",
        timeout_seconds=30,
        web_ext_bin=str(fake),
        cache_dir=str(cache_dir),
    )
    monkeypatch.setenv("OA_AMO_CONFIG", str(config))
    monkeypatch.setenv("OA_TEST_LOG", str(log))
    monkeypatch.setenv("OA_TEST_PENDING", "1")

    url = reverse("publish_extension_download", args=["firefox"])
    unsigned = client.get(url + "?unsigned=1")
    assert unsigned.status_code == 200
    signed_bytes = None
    with zipfile.ZipFile(BytesIO(unsigned.content)) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    entries["META-INF/cose.sig"] = b"signed-by-fake-amo"
    entries["META-INF/manifest.mf"] = b"Manifest-Version: 1.0"
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    signed_bytes = buffer.getvalue()

    waiting = client.get(url)
    assert waiting.status_code == 200
    assert waiting["Content-Type"].startswith("text/html")
    assert "Content-Disposition" not in waiting
    assert waiting["Cache-Control"] == "no-store"
    page = waiting.content.decode("utf-8")
    assert "扩展签名处理中" in page
    assert reverse("publish_extension_status", args=["firefox"]) in page
    assert "下载未签名版本" in page
    assert ('href="%s" download' % url) not in page
    calls = _calls(log)
    assert len(calls) == 1
    argv = calls[0]["argv"]
    assert argv[argv.index("--approval-timeout") + 1] == "0"
    assert not list(cache_dir.glob("*.xpi"))
    assert len(list(cache_dir.glob("*.pending.json"))) == 1

    phase = {"ready": False}

    def fake_state(config, package_bytes, *, timeout=None):
        if phase["ready"]:
            return {"state": "signed", "data": signed_bytes}
        return {"state": "pending"}

    monkeypatch.setattr(extension_signing, "_amo_signature_state", fake_state)
    status_url = reverse("publish_extension_status", args=["firefox"])
    pending = json.loads(client.get(status_url).content.decode("utf-8"))
    assert pending["ok"] is True and pending["state"] == "pending"
    assert pending["ready"] is False

    phase["ready"] = True
    ready = json.loads(client.get(status_url).content.decode("utf-8"))
    assert ready["state"] == "signed" and ready["ready"] is True
    assert list(cache_dir.glob("*.xpi"))
    assert not list(cache_dir.glob("*.pending.json"))

    download = client.get(url)
    assert download.status_code == 200
    assert download["Content-Type"] == "application/x-xpinstall"
    assert download["Content-Disposition"].startswith("attachment;")
    assert download["X-OA-Extension-Signed"] == "1"
    names, _manifest = _zip_info(download.content)
    assert "META-INF/cose.sig" in names
    assert len(_calls(log)) == 1, "等待页查询签名不应重复调用 web-ext 提交"


def test_firefox_download_cache_storage_error_blocks_submission(db, tmp_path, monkeypatch):
    fake = _fake_web_ext(tmp_path)
    demo_user = _user_with("sign_cache_err", {"docs.export"})
    client = _session_client(demo_user.id)
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    log = tmp_path / "calls.jsonl"
    config = _write_config(
        tmp_path,
        api_key="fake-key-555",
        api_secret="fake-secret-666",
        timeout_seconds=30,
        web_ext_bin=str(fake),
        cache_dir=str(blocker / "sign-cache"),
    )
    monkeypatch.setenv("OA_AMO_CONFIG", str(config))
    monkeypatch.setenv("OA_TEST_LOG", str(log))

    response = client.get(reverse("publish_extension_download", args=["firefox"]))
    assert response.status_code == 503
    body = response.content.decode("utf-8")
    assert "缓存目录" in body and "下载未签名版本" in body
    assert "fake-key-555" not in body and "fake-secret-666" not in body
    assert _calls(log) == []
