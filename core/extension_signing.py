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
  仅表示不公开上架，仍会在开发者账号的 AMO 后台生成/更新未公开版本。下载入口
  不再同步等待 AMO 审核：提交时传 ``--approval-timeout 0`` 只完成上传/验证/提交，
  随后返回“签名等待页”；等待页按扩展 ID + 版本号查询 AMO，签名可用后下载并
  缓存已签名 XPI。审核排队时间不受 2 分钟限制，也不会因排队超时返回 503。
- 调用 web-ext 前会先校验缓存目录可写并写入待签名标记；若提交失败、遇到 AMO
  版本重复或尚未取得签名包，后续查询/下载会先按同一版本从 AMO 回取已签名 XPI
  （校验内容与本待签名包一致后写入缓存），不会重复提交同一版本。
- 若 AMO 上已存在同版本号但内容不同（例如站点来源变化导致 host_permissions
  变化），无法复用旧签名包，必须提升清单版本号后再提交。
- 若多个 OA 实例各自使用自己的 AMO 账号签名，应在配置中为各实例设置不同的
  ``gecko_id``，否则同一扩展 ID 只能归属首个提交的 AMO 账号，其他实例会被拒绝。
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import uuid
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
AMO_API_BASE = "https://addons.mozilla.org/api/v5/"
AMO_LOOKUP_POLL_SECONDS = 1.0
AMO_STATUS_TIMEOUT_SECONDS = 8.0
MAX_AMO_RESPONSE_BYTES = 50 * 1024 * 1024

_GECKO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}@[A-Za-z0-9][A-Za-z0-9.-]{0,127}$")

logger = logging.getLogger("oa.publish")


class SigningError(Exception):
    """签名配置或执行失败；消息已脱敏（不含 API key/secret）。"""


class _WebExtFailure(SigningError):
    """携带脱敏后的 web-ext 输出，便于识别 AMO 版本重复错误。"""

    def __init__(self, message: str, output: str = ""):
        super().__init__(message)
        self.output = output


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
            names = archive.namelist()
            has_sig = any(
                name.startswith("META-INF/") and name.endswith((".sig", ".rsa"))
                for name in names
            )
            has_manifest = any(
                name in ("META-INF/manifest.mf", "META-INF/cose.manifest")
                for name in names
            )
            return has_sig and has_manifest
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
    """创建并验证缓存目录可写；失败必须发生在调用 web-ext 提交之前。"""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SigningError(
            "无法创建扩展签名缓存目录（%s）：%s"
            % (cache_dir, exc.strerror or exc)
        ) from exc
    if not cache_dir.is_dir():
        raise SigningError("扩展签名缓存路径不是目录：%s" % cache_dir)
    try:
        os.chmod(cache_dir, 0o700)
    except OSError:
        pass
    probe: Path | None = None
    try:
        fd, name = tempfile.mkstemp(prefix=".write-probe-", dir=str(cache_dir))
        os.close(fd)
        probe = Path(name)
    except OSError as exc:
        raise SigningError(
            "扩展签名缓存目录不可写（%s）：请检查目录属主与权限" % cache_dir
        ) from exc
    finally:
        if probe is not None:
            try:
                probe.unlink()
            except OSError:
                pass
    return cache_dir


def _marker_path(cache_dir: Path, fingerprint: str) -> Path:
    return cache_dir / (fingerprint + ".pending.json")


def _clear_marker(marker_path: Path) -> None:
    try:
        marker_path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _package_manifest(package_bytes: bytes) -> dict:
    try:
        with ZipFile(BytesIO(package_bytes)) as archive:
            raw = archive.read("manifest.json")
        manifest = json.loads(raw.decode("utf-8"))
    except (BadZipFile, KeyError, OSError, UnicodeDecodeError, ValueError):
        return {}
    return manifest if isinstance(manifest, dict) else {}


def _manifest_addon_id(manifest: dict) -> str:
    for key in ("browser_specific_settings", "applications"):
        holder = manifest.get(key)
        if not isinstance(holder, dict):
            continue
        gecko = holder.get("gecko")
        if not isinstance(gecko, dict):
            continue
        value = str(gecko.get("id") or "").strip()
        if value:
            return value
    return ""


def _package_identity(package_bytes: bytes) -> tuple[str, str]:
    manifest = _package_manifest(package_bytes)
    return _manifest_addon_id(manifest), str(manifest.get("version") or "").strip()


def _manifest_contains(expected, actual) -> bool:
    """待签名清单中的字段与值必须原样存在于 AMO 已签名清单中（允许 AMO 追加字段）。"""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(
            key in actual and _manifest_contains(value, actual[key])
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and expected == actual
    return expected == actual


def _matches_package(package_bytes: bytes, signed_bytes: bytes) -> bool:
    """确认 AMO 回取的签名包与本待签名包内容一致，避免复用旧站点/旧内容版本。"""
    try:
        with ZipFile(BytesIO(package_bytes)) as package, ZipFile(
            BytesIO(signed_bytes)
        ) as signed:
            signed_names = set(signed.namelist())
            for info in package.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                if name not in signed_names:
                    return False
                if name == "manifest.json":
                    continue
                if package.read(info) != signed.read(name):
                    return False
            expected = json.loads(package.read("manifest.json").decode("utf-8"))
            actual = json.loads(signed.read("manifest.json").decode("utf-8"))
            return _manifest_contains(expected, actual)
    except (BadZipFile, KeyError, OSError, UnicodeDecodeError, ValueError):
        return False


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _amo_jwt(api_key: str, api_secret: str) -> str:
    """生成 AMO 外部 API 所需的 HS256 JWT（5 分钟有效）。"""
    now = int(time.time())
    header = _b64url(
        json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode(
            "utf-8"
        )
    )
    payload = _b64url(
        json.dumps(
            {
                "iss": api_key,
                "jti": uuid.uuid4().hex,
                "iat": now,
                "exp": now + 300,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = ("%s.%s" % (header, payload)).encode("ascii")
    signature = hmac.new(
        api_secret.encode("utf-8"), signing_input, hashlib.sha256
    ).digest()
    return "%s.%s.%s" % (header, payload, _b64url(signature))


def _amo_version_segment(version: str) -> str:
    # AMO 版本详情接口把不含点号的版本号当作数字 ID；纯数字版本需加 v 前缀强制按版本号查询。
    return "v" + version if re.fullmatch(r"\d+", version) else version


def _amo_origin() -> tuple[str, str, int | None]:
    base = urllib.parse.urlsplit(AMO_API_BASE)
    scheme = (base.scheme or "").lower()
    host = (base.hostname or "").lower()
    port = base.port or (443 if scheme == "https" else 80 if scheme == "http" else None)
    return scheme, host, port


def _validate_amo_url(url: str) -> str:
    """只允许访问当前 AMO API 同源的 HTTPS 地址，避免 JWT 被带到外部主机。"""
    parsed = urllib.parse.urlsplit(str(url or ""))
    scheme, host, port = _amo_origin()
    if not scheme or not host:
        raise SigningError("AMO 请求地址无效")
    target_scheme = (parsed.scheme or "").lower()
    target_host = (parsed.hostname or "").lower()
    target_port = parsed.port or (
        443 if target_scheme == "https" else 80 if target_scheme == "http" else None
    )
    if (
        target_scheme != scheme
        or target_host != host
        or target_port != port
        or parsed.username
        or parsed.password
    ):
        raise SigningError("AMO 请求地址不在允许的 Mozilla 域名范围内")
    return parsed.geturl()


class _AmoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """重定向后的地址必须仍属于 AMO 同源，避免 Authorization 被转发到外部。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urllib.parse.urljoin(req.full_url, newurl)
        _validate_amo_url(url)
        return super().redirect_request(req, fp, code, msg, headers, url)


def _amo_get(
    config: SigningConfig,
    url: str,
    *,
    accept: str = "application/json",
    timeout: float | None = None,
) -> tuple[int, bytes]:
    url = _validate_amo_url(url)
    request = urllib.request.Request(
        url,
        headers={
            "Accept": accept,
            "Authorization": "JWT " + _amo_jwt(config.api_key, config.api_secret),
            "User-Agent": "oa-extension-signing",
        },
        method="GET",
    )
    if config.api_proxy:
        handler = urllib.request.ProxyHandler(
            {"http": config.api_proxy, "https": config.api_proxy}
        )
    else:
        # 与 web-ext 一致：未显式配置 api_proxy 时不使用环境代理。
        handler = urllib.request.ProxyHandler({})
    opener = urllib.request.build_opener(handler, _AmoRedirectHandler())
    wait = timeout if timeout is not None else min(float(config.timeout_seconds), 60.0)
    try:
        with opener.open(request, timeout=wait) as response:
            data = response.read(MAX_AMO_RESPONSE_BYTES + 1)
            status = int(getattr(response, "status", 200))
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(2048)
        except OSError:
            body = b""
        return int(exc.code), body
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise SigningError("访问 Mozilla AMO 失败：%s" % exc) from exc
    if len(data) > MAX_AMO_RESPONSE_BYTES:
        raise SigningError("Mozilla AMO 返回数据超过大小上限")
    return status, data


def _amo_http_error(config: SigningConfig, context: str, status: int, body: bytes) -> SigningError:
    detail = _sanitize_output(body.decode("utf-8", errors="replace"), config)
    suffix = "：%s" % detail if detail else ""
    return SigningError("%s（HTTP %d）%s" % (context, status, suffix))


def _lookup_amo_version(
    config: SigningConfig,
    addon_id: str,
    version: str,
    *,
    timeout: float | None = None,
) -> dict | None:
    if not addon_id or not version:
        return None
    base = AMO_API_BASE if AMO_API_BASE.endswith("/") else AMO_API_BASE + "/"
    url = "%saddons/addon/%s/versions/%s/" % (
        base,
        urllib.parse.quote(addon_id, safe="@._-"),
        urllib.parse.quote(_amo_version_segment(version), safe="._+-"),
    )
    status, body = _amo_get(config, url, timeout=timeout)
    if status == 404:
        return None
    if status in (401, 403):
        raise SigningError(
            "AMO 版本查询认证失败（HTTP %d）：请检查 Mozilla API 凭据与扩展 ID 权限"
            % status
        )
    if status != 200:
        raise _amo_http_error(config, "AMO 版本查询失败", status, body)
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SigningError("AMO 版本查询返回数据无法解析") from exc
    if not isinstance(data, dict):
        raise SigningError("AMO 版本查询返回数据格式异常")
    return data


def _download_amo_signed_xpi(
    config: SigningConfig,
    url: str,
    *,
    timeout: float | None = None,
) -> bytes:
    target = urllib.parse.urljoin(AMO_API_BASE, url)
    status, body = _amo_get(
        config,
        target,
        accept="application/octet-stream",
        timeout=timeout if timeout is not None else float(config.timeout_seconds),
    )
    if status != 200:
        raise _amo_http_error(config, "下载 AMO 已签名 XPI 失败", status, body)
    if not _is_signed_xpi(body):
        raise SigningError("AMO 返回的已签名 XPI 缺少 META-INF 签名信息")
    return body


def _looks_like_duplicate_version(text: str) -> bool:
    lowered = (text or "").lower()
    patterns = (
        "already exists",
        "already submitted",
        "already been uploaded",
        "already been submitted",
        "was uploaded before",
        "uploaded before",
        "duplicate version",
        "version conflict",
        "version is already",
        "same version",
    )
    return any(pattern in lowered for pattern in patterns) or "版本已存在" in (text or "")


def _recover_signed_xpi(config: SigningConfig, package_bytes: bytes) -> bytes | None:
    """尝试按清单 ID + 版本号从 AMO 回取已签名 XPI。

    返回 None 表示 AMO 上尚无该版本（可安全调用 web-ext 提交）；版本已存在但
    未完成签名时等待至超时并报错，避免重复提交；内容不一致时要求提升版本号。
    """
    addon_id, version = _package_identity(package_bytes)
    if not addon_id or not version:
        return None
    deadline = time.monotonic() + float(config.timeout_seconds)
    while True:
        data = _lookup_amo_version(config, addon_id, version)
        if data is None:
            return None
        returned_version = str(data.get("version") or "").strip()
        if returned_version and returned_version != version:
            raise SigningError(
                "AMO 返回的版本号（%s）与待签名版本（%s）不一致" % (returned_version, version)
            )
        file_info = data.get("file")
        file_info = file_info if isinstance(file_info, dict) else {}
        file_status = str(file_info.get("status") or "").strip()
        file_url = str(file_info.get("url") or "").strip()
        if file_status == "public" and file_url:
            signed = _download_amo_signed_xpi(config, file_url)
            if not _matches_package(package_bytes, signed):
                raise SigningError(
                    "AMO 上已存在同版本号但内容不同的扩展；请提升扩展版本号后重试，勿重复提交"
                )
            return signed
        if file_status == "disabled" or bool(data.get("is_disabled")):
            raise SigningError(
                "AMO 上该版本已存在但文件不可用（disabled）；请到 AMO 开发者后台查看，必要时提升版本号"
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SigningError(
                "AMO 上已存在该版本但尚未完成签名/审批，请稍后重试；请勿重复提交，可在 AMO 开发者后台查看状态"
            )
        time.sleep(min(AMO_LOOKUP_POLL_SECONDS, remaining))


def _amo_signature_state(
    config: SigningConfig,
    package_bytes: bytes,
    *,
    timeout: float | None = None,
) -> dict:
    """单次查询 AMO 版本状态；不轮询、不提交，供下载入口与等待页状态查询使用。"""
    addon_id, version = _package_identity(package_bytes)
    if not addon_id or not version:
        return {"state": "missing"}
    data = _lookup_amo_version(config, addon_id, version, timeout=timeout)
    if data is None:
        return {"state": "missing"}
    returned_version = str(data.get("version") or "").strip()
    if returned_version and returned_version != version:
        raise SigningError(
            "AMO 返回的版本号（%s）与待签名版本（%s）不一致" % (returned_version, version)
        )
    file_info = data.get("file")
    file_info = file_info if isinstance(file_info, dict) else {}
    file_status = str(file_info.get("status") or "").strip()
    file_url = str(file_info.get("url") or "").strip()
    if file_status == "public" and file_url:
        download_timeout = max(
            float(timeout or 0),
            min(float(config.timeout_seconds), 30.0),
        )
        signed = _download_amo_signed_xpi(
            config, file_url, timeout=download_timeout
        )
        if not _matches_package(package_bytes, signed):
            raise SigningError(
                "AMO 上已存在同版本号但内容不同的扩展；请提升扩展版本号后重试，勿重复提交"
            )
        return {"state": "signed", "data": signed}
    if file_status == "disabled" or bool(data.get("is_disabled")):
        raise SigningError(
            "AMO 上该版本已存在但文件不可用（disabled）；请到 AMO 开发者后台查看，必要时提升版本号"
        )
    return {"state": "pending"}


def _persist_signed_cache(
    cache_dir: Path, fingerprint: str, marker_path: Path, data: bytes
) -> bool:
    try:
        _write_atomic(cache_dir / (fingerprint + ".xpi"), data)
    except OSError as exc:
        logger.warning("Firefox 扩展签名已取得，但写入本地缓存失败：%s", exc)
        return False
    _clear_marker(marker_path)
    return True


def _extract_package(package_bytes: bytes, target_dir: Path) -> None:
    """把待签名的确定性 zip 解到临时源目录，拒绝越界路径与异常压缩包。"""
    from core.output.zip_safety import ZipSafetyError, check_zip_safety

    try:
        check_zip_safety(package_bytes, required=("manifest.json",))
    except ZipSafetyError as exc:
        raise SigningError("扩展包结构异常：%s" % exc) from exc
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


def _marker_started_at(marker_path: Path) -> int:
    try:
        data = json.loads(marker_path.read_text(encoding="utf-8"))
        return int(data.get("started_at") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def _write_pending_marker(marker_path: Path, package_bytes: bytes) -> None:
    addon_id, version = _package_identity(package_bytes)
    try:
        _write_atomic(
            marker_path,
            json.dumps(
                {
                    "addon_id": addon_id,
                    "version": version,
                    "started_at": int(time.time()),
                },
                ensure_ascii=False,
            ).encode("utf-8"),
        )
    except OSError as exc:
        raise SigningError(
            "无法写入扩展签名状态文件：%s" % (exc.strerror or exc)
        ) from exc


def _run_web_ext(
    config: SigningConfig,
    package_bytes: bytes,
    *,
    approval_timeout: int | None = None,
    allow_pending: bool = False,
) -> bytes | None:
    """调用 web-ext sign；approval_timeout=0 时只提交并跳过等待审核。"""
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
        wait_seconds = (
            config.timeout_seconds
            if approval_timeout is None
            else max(0, int(approval_timeout))
        )
        approval_ms = str(wait_seconds * 1000)
        command = [
            config.web_ext_bin,
            "sign",
            "--source-dir", str(source_dir),
            "--artifacts-dir", str(artifacts_dir),
            "--channel", CHANNEL,
            "--no-input",
            "--no-config-discovery",
            "--timeout", timeout_ms,
            "--approval-timeout", approval_ms,
        ]
        if config.api_proxy:
            command.extend(["--api-proxy", config.api_proxy])
        # approval_timeout=0 时 web-ext 在提交后立即返回（只等待验证阶段）；
        # 否则验证与审批两阶段各自可用满等待上限。
        process_timeout = (
            config.timeout_seconds + 30
            if wait_seconds == 0
            else config.timeout_seconds + wait_seconds + 30
        )
        try:
            proc = subprocess.run(
                command,
                cwd=str(work_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=process_timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise SigningError("无法启动 web-ext：未找到可执行文件") from exc
        except subprocess.TimeoutExpired as exc:
            if wait_seconds == 0:
                message = (
                    "web-ext 提交等待超时（验证最长 %d 秒）；"
                    "Mozilla 可能已收到提交，请稍后重试，系统将优先从 AMO 回取已签名版本"
                    % config.timeout_seconds
                )
            else:
                message = (
                    "web-ext 签名等待超时（验证与审批各最长 %d 秒）；"
                    "Mozilla 可能已收到提交，请稍后重试，系统将优先从 AMO 回取已签名版本"
                    % config.timeout_seconds
                )
            raise SigningError(message) from exc
        except OSError as exc:
            raise SigningError("无法启动 web-ext：%s" % exc) from exc

        output = _sanitize_output(
            "\n".join(part for part in (proc.stdout, proc.stderr) if part),
            config,
        )
        if proc.returncode != 0:
            detail = "：%s" % output if output else ""
            raise _WebExtFailure(
                "Mozilla 签名失败（web-ext 退出码 %d）%s" % (proc.returncode, detail),
                output=output,
            )
        xpis = sorted(artifacts_dir.glob("*.xpi"))
        if not xpis:
            if allow_pending:
                return None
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
    cache_dir = config.cache_dir
    fingerprint = hashlib.sha256(package_bytes).hexdigest()
    marker_path = _marker_path(cache_dir, fingerprint)
    cached = _read_cached(cache_dir, fingerprint)
    if cached is not None:
        _clear_marker(marker_path)
        return {"data": cached, "cached": True, "fingerprint": fingerprint}
    cache_dir = _ensure_cache_dir(cache_dir)

    lock_path = cache_dir / (fingerprint + ".lock")
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        raise SigningError(
            "无法创建扩展签名锁文件：%s" % (exc.strerror or exc)
        ) from exc
    with os.fdopen(fd, "a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            cached = _read_cached(cache_dir, fingerprint)
            if cached is not None:
                _clear_marker(marker_path)
                return {"data": cached, "cached": True, "fingerprint": fingerprint}

            # 上次提交后未成功缓存：先按同一扩展 ID + 版本号从 AMO 回取签名包，
            # 避免再次调用 web-ext 上传同一版本造成版本冲突。
            if marker_path.is_file():
                recovered = _recover_signed_xpi(config, package_bytes)
                if recovered is not None:
                    _persist_signed_cache(cache_dir, fingerprint, marker_path, recovered)
                    return {
                        "data": recovered,
                        "cached": False,
                        "fingerprint": fingerprint,
                    }

            _write_pending_marker(marker_path, package_bytes)

            try:
                data = _run_web_ext(config, package_bytes)
            except _WebExtFailure as exc:
                # 兼容升级前已提交到 AMO 但未缓存、且没有待签名标记的版本：
                # web-ext 再次提交会得到版本重复错误，此时改为从 AMO 回取。
                if _looks_like_duplicate_version(exc.output):
                    recovered = _recover_signed_xpi(config, package_bytes)
                    if recovered is not None:
                        _persist_signed_cache(
                            cache_dir, fingerprint, marker_path, recovered
                        )
                        return {
                            "data": recovered,
                            "cached": False,
                            "fingerprint": fingerprint,
                        }
                raise
            _persist_signed_cache(cache_dir, fingerprint, marker_path, data)
            return {"data": data, "cached": False, "fingerprint": fingerprint}
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def _open_fingerprint_lock(cache_dir: Path, fingerprint: str):
    lock_path = cache_dir / (fingerprint + ".lock")
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        raise SigningError(
            "无法创建扩展签名锁文件：%s" % (exc.strerror or exc)
        ) from exc
    return os.fdopen(fd, "a+")


def prepare_firefox_download(package_bytes: bytes) -> dict:
    """下载入口的快速决策（不等待 AMO 审核队列）。

    返回：
    - ``{"state": "unconfigured"}``：未配置 Mozilla 凭据；
    - ``{"state": "signed", "data": bytes, "cached": bool, ...}``：缓存命中或本次已取得签名包；
    - ``{"state": "pending", ...}``：已提交/已尝试提交，等待 Mozilla 审核与签名。
    配置、缓存目录或提交失败抛出 `SigningError`。
    """
    config, error = resolve_config()
    if error:
        raise SigningError(error)
    if config is None:
        return {"state": "unconfigured"}
    fingerprint = hashlib.sha256(package_bytes).hexdigest()
    marker_path = _marker_path(config.cache_dir, fingerprint)
    cached = _read_cached(config.cache_dir, fingerprint)
    if cached is not None:
        _clear_marker(marker_path)
        return {
            "state": "signed", "data": cached, "cached": True,
            "fingerprint": fingerprint,
        }
    cache_dir = _ensure_cache_dir(config.cache_dir)
    with _open_fingerprint_lock(cache_dir, fingerprint) as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            cached = _read_cached(cache_dir, fingerprint)
            if cached is not None:
                _clear_marker(marker_path)
                return {
                    "state": "signed", "data": cached, "cached": True,
                    "fingerprint": fingerprint,
                }

            # 已有提交标记：只做一次快速 AMO 查询，不重复提交、不长时间轮询。
            if marker_path.is_file():
                try:
                    outcome = _amo_signature_state(
                        config, package_bytes,
                        timeout=AMO_STATUS_TIMEOUT_SECONDS,
                    )
                except SigningError as exc:
                    if "访问 Mozilla AMO 失败" in str(exc) or "查询失败" in str(exc):
                        return {
                            "state": "pending",
                            "message": "暂时无法查询 Mozilla 签名状态，请稍后重试。",
                            "fingerprint": fingerprint,
                        }
                    raise
                if outcome["state"] == "signed":
                    data = outcome["data"]
                    _persist_signed_cache(
                        cache_dir, fingerprint, marker_path, data
                    )
                    return {
                        "state": "signed", "data": data, "cached": False,
                        "fingerprint": fingerprint,
                    }
                if outcome["state"] == "pending":
                    return {"state": "pending", "fingerprint": fingerprint}
                # AMO 尚未查到该版本：近期提交先继续等待；超过 2 分钟仍无版本
                # 再允许重新提交（上次可能在上传/验证阶段就失败）。
                started_at = _marker_started_at(marker_path)
                if started_at and time.time() - started_at < 120:
                    return {"state": "pending", "fingerprint": fingerprint}
                _clear_marker(marker_path)

            _write_pending_marker(marker_path, package_bytes)
            try:
                data = _run_web_ext(
                    config, package_bytes,
                    approval_timeout=0, allow_pending=True,
                )
            except _WebExtFailure as exc:
                if _looks_like_duplicate_version(exc.output):
                    outcome = _amo_signature_state(
                        config, package_bytes,
                        timeout=AMO_STATUS_TIMEOUT_SECONDS,
                    )
                    if outcome["state"] == "signed":
                        data = outcome["data"]
                        _persist_signed_cache(
                            cache_dir, fingerprint, marker_path, data
                        )
                        return {
                            "state": "signed", "data": data, "cached": False,
                            "fingerprint": fingerprint,
                        }
                    if outcome["state"] == "pending":
                        return {"state": "pending", "fingerprint": fingerprint}
                raise
            if data is not None:
                _persist_signed_cache(cache_dir, fingerprint, marker_path, data)
                return {
                    "state": "signed", "data": data, "cached": False,
                    "fingerprint": fingerprint,
                }
            return {"state": "pending", "fingerprint": fingerprint}
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def firefox_signing_status(package_bytes: bytes) -> dict:
    """等待页/状态接口使用的查询：检查缓存与 AMO 状态，不阻塞审核队列。"""
    config, error = resolve_config()
    if error:
        return {"state": "error", "message": error}
    if config is None:
        return {"state": "unconfigured"}
    fingerprint = hashlib.sha256(package_bytes).hexdigest()
    marker_path = _marker_path(config.cache_dir, fingerprint)
    cached = _read_cached(config.cache_dir, fingerprint)
    if cached is not None:
        _clear_marker(marker_path)
        return {
            "state": "signed", "cached": True, "fingerprint": fingerprint,
        }
    if not marker_path.is_file():
        return {"state": "idle", "fingerprint": fingerprint}
    try:
        outcome = _amo_signature_state(
            config, package_bytes, timeout=AMO_STATUS_TIMEOUT_SECONDS
        )
    except SigningError as exc:
        message = str(exc)
        if "访问 Mozilla AMO 失败" in message or "查询失败" in message:
            return {
                "state": "pending",
                "message": "暂时无法查询 Mozilla 签名状态，将自动重试。",
                "fingerprint": fingerprint,
            }
        return {"state": "error", "message": message, "fingerprint": fingerprint}
    if outcome["state"] == "signed":
        cache_dir = _ensure_cache_dir(config.cache_dir)
        if not _persist_signed_cache(
            cache_dir, fingerprint, marker_path, outcome["data"]
        ):
            return {
                "state": "error",
                "message": "签名已完成但写入本地缓存失败，请联系管理员检查签名缓存目录权限。",
                "fingerprint": fingerprint,
            }
        return {
            "state": "signed", "cached": False, "fingerprint": fingerprint,
        }
    if outcome["state"] == "pending":
        return {
            "state": "pending",
            "message": "已提交 Mozilla，正在等待审核与签名；排队时间不固定，请稍候。",
            "fingerprint": fingerprint,
        }
    return {
        "state": "pending",
        "message": "已提交 Mozilla，正在等待 AMO 返回版本信息。",
        "fingerprint": fingerprint,
    }
