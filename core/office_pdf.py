"""外部 Office 模板转 PDF（F3）：用 LibreOffice headless 提供浏览器内预览/打印。

负责 LibreOffice headless 的文档转换：DOCX/XLSX/ODT/ODS ↔ PDF 及 ODF 互转。
只接收系统内的模板/导出字节，不把用户任意上传文件直接交给转换器。
每次转换使用独立临时目录与独立 UserInstallation，避免并发时 LibreOffice 配置文件锁冲突。
LibreOffice 不可用或超时由调用方回退到直接下载文件，不影响原有导出路径。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote

from django.conf import settings

logger = logging.getLogger("oa.office")

SUPPORTED_SUFFIXES = {".docx", ".xlsx", ".odt", ".ods"}
SUPPORTED_TARGETS = {"pdf", "docx", "xlsx", "odt", "ods"}


class PdfConversionError(Exception):
    """文档转换环境不可用、超时或输出失败。"""


def _binary() -> str | None:
    candidates = []
    configured = getattr(settings, "LIBREOFFICE_BIN", "") or ""
    if configured:
        candidates.append(configured)
    # Apache/mod_wsgi 的 PATH 可能比登录 shell 更短，绝对路径兜底，
    # 避免明明装了 LibreOffice 却被判定为「未安装」而静默回退网页稿纸。
    candidates.extend([
        "/usr/bin/libreoffice",
        "/usr/bin/soffice",
        "/usr/lib/libreoffice/program/soffice",
        "libreoffice",
        "soffice",
    ])
    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return found
    return None


def available() -> bool:
    """当前环境是否能生成 PDF；界面据此决定是否展示预览入口。"""
    return _binary() is not None


def _tail(value: str | bytes | None, limit: int = 4000) -> str:
    """截断 LibreOffice 输出，避免一次失败把日志刷满。"""
    if not value:
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    value = value.strip()
    return value[-limit:] if len(value) > limit else value


def _subprocess_env() -> dict[str, str]:
    """给 LibreOffice 子进程一个可用的最小 PATH。

    ``/usr/bin/libreoffice`` 是 shell 包装脚本，内部要靠 ``dirname``、
    ``readlink`` 等定位 ``oosplash``。Apache/mod_wsgi 的 PATH 可能为空或很短，
    只把二进制写成绝对路径仍会让包装脚本去找 ``$PWD/oosplash`` 而失败。
    """
    env = os.environ.copy()
    parts = [item for item in (env.get("PATH") or "").split(os.pathsep) if item]
    for folder in ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin",
                   "/usr/bin", "/sbin", "/bin"):
        if folder not in parts:
            parts.append(folder)
    env["PATH"] = os.pathsep.join(parts)
    return env


def _listing(path: Path) -> str:
    try:
        names = sorted(item.name for item in path.iterdir())
    except OSError as exc:
        return "读取失败(%s)" % exc
    return ",".join(names) if names else "(空)"


def _log_failure(label: str, proc: subprocess.CompletedProcess,
                 command: list[str], out_dir: Path, profile: Path,
                 root: Path) -> None:
    """失败时把判断所需的环境与输出打进 Apache/Journal 日志。

    这条日志不包含文档正文，只记录临时目录、环境与 LibreOffice 输出，
    便于区分「沙箱/权限」与「模板本身损坏」。
    """
    shm = Path("/dev/shm")
    logger.error(
        "LibreOffice %s失败：rc=%s out_dir=[%s] profile=[%s] "
        "root=[%s] HOME=%r TMPDIR=%r XDG_CACHE_HOME=%r USER=%r uid=%s gid=%s "
        "PATH=%r LANG=%r LC_ALL=%r /dev/shm=%s shm_writable=%s "
        "command=%r stdout=%r stderr=%r",
        label,
        proc.returncode,
        _listing(out_dir),
        _listing(profile),
        root,
        os.environ.get("HOME"),
        os.environ.get("TMPDIR"),
        os.environ.get("XDG_CACHE_HOME"),
        os.environ.get("USER") or os.environ.get("LOGNAME"),
        os.getuid(),
        os.getgid(),
        _subprocess_env().get("PATH"),
        os.environ.get("LANG"),
        os.environ.get("LC_ALL"),
        shm.is_dir(),
        os.access(shm, os.W_OK) if shm.is_dir() else False,
        command,
        _tail(proc.stdout),
        _tail(proc.stderr),
    )


def convert_format(data: bytes, suffix: str, target: str,
                   timeout: int | None = None) -> bytes:
    """用 LibreOffice headless 转换文档格式（DOCX/XLSX/ODT/ODS ↔ PDF 等）。

    源格式与目标格式相同（或目标不是 LibreOffice 可写格式）时直接返回原字节。
    """
    suffix = ("." + (suffix or "").lstrip(".")).lower()
    target = (target or "").lower().lstrip(".")
    if suffix not in SUPPORTED_SUFFIXES:
        raise PdfConversionError("不支持的文档格式：%s" % (suffix or "未知"))
    if target not in SUPPORTED_TARGETS:
        raise PdfConversionError("不支持的输出格式：%s" % (target or "未知"))
    if suffix == "." + target:
        return data
    binary = _binary()
    if binary is None:
        raise PdfConversionError("当前环境未安装 LibreOffice，无法转换文档格式")

    seconds = timeout or int(getattr(settings, "LIBREOFFICE_TIMEOUT", 60))
    with tempfile.TemporaryDirectory(prefix="oa-convert-") as temp_dir:
        root = Path(temp_dir)
        source = root / ("source" + suffix)
        source.write_bytes(data)
        out_dir = root / "out"
        out_dir.mkdir()
        profile = root / "profile"
        profile.mkdir()

        command = [
            binary,
            "-env:UserInstallation=file://%s" % quote(str(profile)),
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--nodefault",
            "--convert-to",
            target,
            "--outdir",
            str(out_dir),
            str(source),
        ]
        try:
            proc = subprocess.run(
                command, capture_output=True, text=True, errors="replace",
                timeout=seconds, check=False, env=_subprocess_env())
        except subprocess.TimeoutExpired as exc:
            logger.error(
                "LibreOffice 单文件转换超时：%ss command=%r HOME=%r TMPDIR=%r PATH=%r",
                seconds, command, os.environ.get("HOME"), os.environ.get("TMPDIR"),
                _subprocess_env().get("PATH"))
            raise PdfConversionError("文档转换超时") from exc

        output = out_dir / (source.stem + "." + target)
        if proc.returncode != 0 or not output.exists():
            _log_failure("单文件转换", proc, command, out_dir, profile, root)
            lines = (proc.stderr or proc.stdout or "").strip().splitlines()
            detail = ("：" + lines[-1]) if lines else ("（返回码 %s）" % proc.returncode)
            raise PdfConversionError("文档转换失败" + detail)
        return output.read_bytes()


def convert_many(items: list[tuple[bytes, str]], target: str,
                 timeout: int | None = None) -> list[bytes]:
    """批量转换，返回顺序与 ``items`` 一致；需要转换的文件只启动一次 LibreOffice。

    批量 ODT/ODS 导出用它避免“一个文件一次进程启动”的开销。
    """
    target = (target or "").lower().lstrip(".")
    if target not in SUPPORTED_TARGETS:
        raise PdfConversionError("不支持的输出格式：%s" % (target or "未知"))
    results: list[bytes | None] = [None] * len(items)
    pending: list[tuple[int, bytes, str]] = []
    for index, (data, suffix) in enumerate(items):
        suffix = ("." + (suffix or "").lstrip(".")).lower()
        if suffix not in SUPPORTED_SUFFIXES:
            raise PdfConversionError("不支持的文档格式：%s" % (suffix or "未知"))
        if suffix == "." + target:
            results[index] = data
        else:
            pending.append((index, data, suffix))
    if not pending:
        return [item or b"" for item in results]
    binary = _binary()
    if binary is None:
        raise PdfConversionError("当前环境未安装 LibreOffice，无法转换文档格式")

    seconds = timeout or min(600, max(60, 10 * len(pending)))
    with tempfile.TemporaryDirectory(prefix="oa-convert-batch-") as temp_dir:
        root = Path(temp_dir)
        out_dir = root / "out"
        out_dir.mkdir()
        profile = root / "profile"
        profile.mkdir()
        sources = []
        for order, (index, data, suffix) in enumerate(pending):
            source = root / ("source_%04d%s" % (order, suffix))
            source.write_bytes(data)
            sources.append((order, source))
        command = [
            binary,
            "-env:UserInstallation=file://%s" % quote(str(profile)),
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--nodefault",
            "--convert-to",
            target,
            "--outdir",
            str(out_dir),
            *[str(source) for _order, source in sources],
        ]
        try:
            proc = subprocess.run(
                command, capture_output=True, text=True, errors="replace",
                timeout=seconds, check=False, env=_subprocess_env())
        except subprocess.TimeoutExpired as exc:
            logger.error(
                "LibreOffice 批量转换超时：%ss command=%r HOME=%r TMPDIR=%r PATH=%r",
                seconds, command, os.environ.get("HOME"), os.environ.get("TMPDIR"),
                _subprocess_env().get("PATH"))
            raise PdfConversionError("文档批量转换超时") from exc

        detail = ""
        for order, (index, _data, _suffix) in enumerate(pending):
            output = out_dir / ("source_%04d.%s" % (order, target))
            if not output.exists():
                lines = (proc.stderr or proc.stdout or "").strip().splitlines()
                detail = ("：" + lines[-1]) if lines else ("（返回码 %s）" % proc.returncode)
                break
            results[index] = output.read_bytes()
        if proc.returncode != 0 or any(item is None for item in results):
            _log_failure("批量转换", proc, command, out_dir, profile, root)
            detail = detail or ("（返回码 %s）" % proc.returncode)
            raise PdfConversionError("文档批量转换失败" + detail)
        return [item or b"" for item in results]


def convert_to_pdf(data: bytes, suffix: str, timeout: int | None = None) -> bytes:
    """把 DOCX/XLSX/ODT/ODS 字节转成 PDF 字节；失败抛 ``PdfConversionError``。"""
    return convert_format(data, suffix, "pdf", timeout)
