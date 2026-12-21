"""Firefox 扩展自动签名（web-ext sign，AMO unlisted）。

安全与运维约定：
- Mozilla API key/secret 属于**每个 OA 实例各自申请**的 AMO 开发者凭据，不提供
  网页输入框、不写入数据库、不入仓库；只允许从本机安全位置读取：
  1) 进程环境变量 ``OA_AMO_API_KEY`` / ``OA_AMO_API_SECRET``（通常由 systemd
     EnvironmentFile 注入，文件应 ``chmod 600`` 且仅服务账号可读）；
  2) 本机 TOML 文件（默认 ``config/amo.toml``，可用 ``OA_AMO_CONFIG`` 指定）；
     权限必须为 0600（拒绝组/其他用户可读），文件已在 .gitignore 中忽略。
- 凭据仅通过子进程环境变量传入 web-ext，**不放进命令行参数**，且禁用 web-ext
  自身配置发现，避免误用本机共享配置或把密钥暴露在 `ps` 输出里。
- 签名产物按“待签名包内容 SHA-256”缓存在本机私有目录（默认
  ``var/extension-signing``，目录 0700 / 文件 0600）。签名成功并写入缓存后，
  同一指纹的内容直接复用、不再提交；扩展内容或站点来源变化会得到新的缓存键，
  需要同步升级清单版本号。
- ``web-ext sign --channel unlisted`` 本身会向 Mozilla AMO 提交扩展：unlisted
  仅表示不公开上架，仍会在开发者账号的 AMO 后台生成/更新未公开版本；若提交后
  本地等待超时或下载签名包失败，AMO 上可能已存在该版本，重试前应先核对 AMO
  并提升清单版本号。
- 若多个 OA 实例各自使用自己的 AMO 账号签名，应在配置中为各实例设置不同的
  ``gecko_id``，否则同一扩展 ID 只能归属首个提交的 AMO 账号，其他实例会被拒绝。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from django.conf import settings

ENV_API_KEY = "OA_AMO_API_KEY"
ENV_API_SECRET = "OA_AMO_API_SECRET"
ENV_CONFIG = "OA_AMO_CONFIG"
ENV_GECKO_ID = "OA_AMO_GECKO_ID"
ENV_TIMEOUT = "OA_AMO_TIMEOUT"
ENV_WEB_EXT_BIN = "OA_WEB_EXT_BIN"
ENV_CACHE_DIR = "OA_AMO_CACHE_DIR"
ENV_API_PROXY = "OA_AMO_API_PROXY"

DEFAULT_CONFIG_PATH = Path(settings.BASE_DIR) / "config" / "amo.toml"
DEFAULT_CACHE_DIR = Path(settings.BASE_DIR) / "var" / "extension-signing"
DEFAULT_TIMEOUT_SECONDS = 120
MIN_TIMEOUT_SECONDS = 10
MAX_TIMEOUT_SECONDS = 900
CHANNEL = "unlisted"

_GECKO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}@[A-Za-z0-9][A-Za-z0-9.-]{0,127}$")


class SigningError(Exception):
    """签名配置或执行失败；消息已脱敏（不含 API key/secret）。"""


@dataclass(frozen=True)
class SigningConfig:
    api_key: str = field(repr=False)
    api_secret: str = field(repr=False)
    gecko_id: str = ""
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    web_ext_bin: str = ""
    api_proxy: str = ""
    cache_dir: Path = DEFAULT_CACHE_DIR
    source: str = ""  # "env" | "file"
    config_path: str = ""


def _resolve_binary(configured: str) -> str:
    value = (configured or "web-ext").strip()
    if os.path.sep in value:
        path = Path(value).expanduser()
        if not path.is_file() or not os.access(path, os.X_OK):
            return ""
        return str(path)
    return shutil.which(value) or ""


def _parse_timeout(raw) -> int:
    if raw in (None, ""):
        return DEFAULT_TIMEOUT_SECONDS
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise SigningError("签名超时时间应为整数秒") from exc
    if value < MIN_TIMEOUT_SECONDS or value > MAX_TIMEOUT_SECONDS:
        raise SigningError(
            "签名超时时间应在 %d-%d 秒之间" % (MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS)
        )
    return value


def _validate_gecko_id(raw: str) -> str:
    value = (raw or "").strip()
    if value and (len(value) > 192 or not _GECKO_ID_RE.match(value)):
        raise SigningError("gecko_id 格式无效（应类似 name@example.org）")
    return value


def _read_secret_file(path: Path) -> dict:
    """读取 0600 的本机凭据文件；拒绝组/其他用户可读的路径。"""
    try:
        info = path.stat()
    except OSError as exc:
        raise SigningError("无法读取 Mozilla 凭据文件：%s" % path) from exc
    if not stat.S_ISREG(info.st_mode):
        raise SigningError("Mozilla 凭据路径不是普通文件：%s" % path)
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise SigningError(
            "Mozilla 凭据文件权限过宽（必须仅属主可读写，请 chmod 600 %s）" % path
        )
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SigningError("Mozilla 凭据文件解析失败：%s" % exc) from exc
    section = data.get("amo")
    if not isinstance(section, dict):
        raise SigningError("Mozilla 凭据文件缺少 [amo] 段")
    return section


def resolve_config() -> tuple[SigningConfig | None, str]:
    """返回 `(config, error)`；两者都为空/空串表示尚未配置（未启用自动签名）。"""
    env_key = os.environ.get(ENV_API_KEY, "").strip()
    env_secret = os.environ.get(ENV_API_SECRET, "").strip()
    source = ""
    config_path = ""
    raw: dict = {}
    if env_key or env_secret:
        if not env_key or not env_secret:
            return None, "环境变量 %s 与 %s 必须同时设置" % (ENV_API_KEY, ENV_API_SECRET)
        raw = {
            "api_key": env_key,
            "api_secret": env_secret,
            "gecko_id": os.environ.get(ENV_GECKO_ID, ""),
            "timeout_seconds": os.environ.get(ENV_TIMEOUT, ""),
            "web_ext_bin": os.environ.get(ENV_WEB_EXT_BIN, ""),
            "cache_dir": os.environ.get(ENV_CACHE_DIR, ""),
            "api_proxy": os.environ.get(ENV_API_PROXY, ""),
        }
        source = "env"
    else:
        explicit = os.environ.get(ENV_CONFIG, "").strip()
        path = Path(explicit).expanduser() if explicit else DEFAULT_CONFIG_PATH
        if not path.exists():
            if explicit:
                return None, "Mozilla 凭据配置文件不存在：%s" % path
            return None, ""
        try:
            section = _read_secret_file(path)
        except SigningError as exc:
            return None, str(exc)
        raw = {
            "api_key": section.get("api_key", ""),
            "api_secret": section.get("api_secret", ""),
            "gecko_id": section.get("gecko_id", ""),
            "timeout_seconds": section.get("timeout_seconds", ""),
            "web_ext_bin": section.get("web_ext_bin", ""),
            "cache_dir": os.environ.get(ENV_CACHE_DIR, "") or section.get("cache_dir", ""),
            "api_proxy": section.get("api_proxy", ""),
        }
        source = "file"
        config_path = str(path)

    api_key = str(raw.get("api_key") or "").strip()
    api_secret = str(raw.get("api_secret") or "").strip()
    if not api_key or not api_secret:
        return None, "Mozilla API key/secret 未填写完整"
    try:
        gecko_id = _validate_gecko_id(str(raw.get("gecko_id") or ""))
        timeout = _parse_timeout(raw.get("timeout_seconds"))
    except SigningError as exc:
        return None, str(exc)
    api_proxy = str(raw.get("api_proxy") or "").strip()
    if api_proxy and not api_proxy.startswith(("http://", "https://")):
        return None, "api_proxy 必须以 http:// 或 https:// 开头"
    binary = _resolve_binary(str(raw.get("web_ext_bin") or ""))
    if not binary:
        return None, "未找到 web-ext 可执行文件（请安装 web-ext 或设置 %s）" % ENV_WEB_EXT_BIN
    cache_dir = raw.get("cache_dir") or DEFAULT_CACHE_DIR
    return SigningConfig(
        api_key=api_key,
        api_secret=api_secret,
        gecko_id=gecko_id,
        timeout_seconds=timeout,
        web_ext_bin=binary,
        api_proxy=api_proxy,
        cache_dir=Path(cache_dir).expanduser(),
        source=source,
        config_path=config_path,
    ), ""


def gecko_id_override() -> str:
    """签名配置中的自定义扩展 ID；未配置或配置异常时返回空串（使用清单默认值）。"""
    config, _error = resolve_config()
    return config.gecko_id if config is not None else ""


def default_gecko_id() -> str:
    """读取扩展 Firefox 清单中的默认 gecko.id（展示用）。"""
    manifest_path = Path(settings.BASE_DIR) / "extensions" / "content-bridge" / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    gecko = (manifest.get("browser_specific_settings") or {}).get("gecko") or {}
    return str(gecko.get("id") or "")


def _cache_stats(cache_dir: Path) -> tuple[int, int]:
    try:
        files = list(cache_dir.glob("*.xpi"))
    except OSError:
        return 0, 0
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return len(files), total


def status(default_gecko_id: str = "") -> dict:
    """给管理页/指引页展示的状态摘要；绝不包含 API key/secret。"""
    config, error = resolve_config()
    files = 0
    size = 0
    cache_dir = DEFAULT_CACHE_DIR
    if config is not None:
        cache_dir = config.cache_dir
        files, size = _cache_stats(cache_dir)
    return {
        "configured": config is not None,
        "error": error,
        "source": config.source if config is not None else "",
        "source_label": (
            "环境变量" if config is not None and config.source == "env"
            else "本地密钥文件" if config is not None else ""
        ),
        "config_path": config.config_path if config is not None else "",
        "gecko_id": (config.gecko_id if config is not None else "") or default_gecko_id,
        "gecko_id_custom": bool(config is not None and config.gecko_id),
        "cache_dir": str(cache_dir),
        "cache_files": files,
        "cache_bytes": size,
        "timeout_seconds": config.timeout_seconds if config is not None else DEFAULT_TIMEOUT_SECONDS,
        "web_ext_bin": config.web_ext_bin if config is not None else "",
        "api_proxy": config.api_proxy if config is not None else "",
    }


def _is_signed_xpi(data: bytes) -> bool:
    try:
        with ZipFile(BytesIO(data)) as archive:
            return any(name.startswith("META-INF/") for name in archive.namelist())
    except BadZipFile:
        return False


def _read_cached(cache_dir: Path, fingerprint: str) -> bytes | None:
    path = cache_dir / (fingerprint + ".xpi")
    if not path.is_file():
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if not _is_signed_xpi(data):
        return None
    return data


def _write_atomic(path: Path, data) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _ensure_cache_dir(cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(cache_dir, 0o700)
    except OSError:
        pass
    return cache_dir


def _extract_package(package_bytes: bytes, target_dir: Path) -> None:
    """把待签名的确定性 zip 解到临时源目录，拒绝越界路径。"""
    with ZipFile(BytesIO(package_bytes)) as archive:
        for info in archive.infolist():
            rel = PurePosixPath(info.filename)
            if info.is_dir():
                continue
            if rel.is_absolute() or ".." in rel.parts or not rel.parts:
                raise SigningError("扩展包包含非法路径：%s" % info.filename)
            target = target_dir.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))


def _sanitize_output(text: str, config: SigningConfig) -> str:
    value = text or ""
    for secret in (config.api_key, config.api_secret):
        if secret:
            value = value.replace(secret, "***")
    value = " ".join(value.split())
    return value[-500:]


def _run_web_ext(config: SigningConfig, package_bytes: bytes) -> bytes:
    cache_dir = config.cache_dir
    with tempfile.TemporaryDirectory(prefix="oa-sign-", dir=str(cache_dir)) as tmp:
        os.chmod(tmp, 0o700)
        root = Path(tmp)
        source_dir = root / "src"
        artifacts_dir = root / "artifacts"
        work_dir = root / "work"
        for directory in (source_dir, artifacts_dir, work_dir):
            directory.mkdir(mode=0o700)
        _extract_package(package_bytes, source_dir)

        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("WEB_EXT_")
        }
        env["WEB_EXT_API_KEY"] = config.api_key
        env["WEB_EXT_API_SECRET"] = config.api_secret
        env["WEB_EXT_CHANNEL"] = CHANNEL
        timeout_ms = str(int(config.timeout_seconds) * 1000)
        command = [
            config.web_ext_bin,
            "sign",
            "--source-dir", str(source_dir),
            "--artifacts-dir", str(artifacts_dir),
            "--channel", CHANNEL,
            "--no-input",
            "--no-config-discovery",
            "--timeout", timeout_ms,
            "--approval-timeout", timeout_ms,
        ]
        if config.api_proxy:
            command.extend(["--api-proxy", config.api_proxy])
        try:
            proc = subprocess.run(
                command,
                cwd=str(work_dir),
                env=env,
                capture_output=True,
                text=True,
                # web-ext 会先后等待构建校验（--timeout）与 AMO 审批
                # （--approval-timeout），两阶段各自可用满 timeout_seconds；
                # 外层子进程超时必须覆盖两阶段之和，再加少量收尾余量。
                timeout=config.timeout_seconds * 2 + 30,
                check=False,
            )
        except FileNotFoundError as exc:
            raise SigningError("无法启动 web-ext：未找到可执行文件") from exc
        except subprocess.TimeoutExpired as exc:
            raise SigningError(
                "web-ext 签名等待超时（验证与审批各最长 %d 秒）；"
                "Mozilla 可能已收到提交，请先在 AMO 查看后再重试"
                % config.timeout_seconds
            ) from exc
        except OSError as exc:
            raise SigningError("无法启动 web-ext：%s" % exc) from exc

        output = _sanitize_output(
            "\n".join(part for part in (proc.stdout, proc.stderr) if part),
            config,
        )
        if proc.returncode != 0:
            detail = "：%s" % output if output else ""
            raise SigningError("Mozilla 签名失败（web-ext 退出码 %d）%s" % (proc.returncode, detail))
        xpis = sorted(artifacts_dir.glob("*.xpi"))
        if not xpis:
            detail = "：%s" % output if output else ""
            raise SigningError("web-ext 未生成签名 XPI%s" % detail)
        data = xpis[0].read_bytes()
        if not _is_signed_xpi(data):
            raise SigningError("web-ext 生成的 XPI 缺少 META-INF 签名信息")
        return data


def sign_firefox_package(package_bytes: bytes) -> dict:
    """对 Firefox 扩展包执行（或复用缓存的）AMO unlisted 签名。

    返回 ``{"data": bytes, "cached": bool, "fingerprint": str}``；
    失败抛出 `SigningError`（消息脱敏，不含凭据）。
    """
    config, error = resolve_config()
    if error:
        raise SigningError(error)
    if config is None:
        raise SigningError("未配置 Mozilla API 凭据")
    cache_dir = _ensure_cache_dir(config.cache_dir)
    fingerprint = hashlib.sha256(package_bytes).hexdigest()
    cached = _read_cached(cache_dir, fingerprint)
    if cached is not None:
        return {"data": cached, "cached": True, "fingerprint": fingerprint}

    lock_path = cache_dir / (fingerprint + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            cached = _read_cached(cache_dir, fingerprint)
            if cached is not None:
                return {"data": cached, "cached": True, "fingerprint": fingerprint}
            data = _run_web_ext(config, package_bytes)
            _write_atomic(cache_dir / (fingerprint + ".xpi"), data)
            return {"data": data, "cached": False, "fingerprint": fingerprint}
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)
