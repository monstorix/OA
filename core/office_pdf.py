"""外部 Office 模板转 PDF（F3）：用 LibreOffice headless 提供浏览器内预览/打印。

负责 LibreOffice headless 的文档转换：DOCX/XLSX/ODT/ODS ↔ PDF 及 ODF 互转。
只接收系统内的模板/导出字节，不把用户任意上传文件直接交给转换器。
每次转换使用独立临时目录与独立 UserInstallation，避免并发时 LibreOffice 配置文件锁冲突。
LibreOffice 不可用或超时由调用方回退到直接下载文件，不影响原有导出路径。
"""

from __future__ import annotations

import logging
import os
import signal
import shutil
import subprocess
import tempfile
import threading
from contextlib import contextmanager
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


def _subprocess_env(home: Path | None = None) -> dict[str, str]:
    """给 LibreOffice 子进程一个可用的最小环境。

    ``/usr/bin/libreoffice`` 是 shell 包装脚本，内部要靠 ``dirname``、
    ``readlink`` 等定位 ``oosplash``。Apache/mod_wsgi 的 PATH 可能为空或很短，
    只把二进制写成绝对路径仍会让包装脚本去找 ``$PWD/oosplash`` 而失败。
    不继承 OA_* 配置与数据库口令等宿主环境；传入临时目录时 HOME/TMPDIR/
    XDG_* 全部指向该目录，避免写宿主配置或互相污染。
    """
    env: dict[str, str] = {}
    for key in ("PATH", "LANG", "LC_ALL", "LANGUAGE", "TZ", "USER", "LOGNAME"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    parts = [item for item in (env.get("PATH") or "").split(os.pathsep) if item]
    for folder in ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin",
                   "/usr/bin", "/sbin", "/bin"):
        if folder not in parts:
            parts.append(folder)
    env["PATH"] = os.pathsep.join(parts)
    if home is not None:
        cache = home / "cache"
        config = home / "config"
        runtime = home / "runtime"
        for folder in (home, cache, config, runtime):
            folder.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(home)
        env["TMPDIR"] = str(home)
        env["XDG_CACHE_HOME"] = str(cache)
        env["XDG_CONFIG_HOME"] = str(config)
        env["XDG_RUNTIME_DIR"] = str(runtime)
    return env


_SEM_LOCK = threading.Lock()
_SEMAPHORE: threading.BoundedSemaphore | None = None
_SEMAPHORE_SIZE = 0


def _conversion_semaphore() -> threading.BoundedSemaphore:
    """按 ``LIBREOFFICE_MAX_CONCURRENCY``（默认 2）限制同时运行的转换进程数。"""
    global _SEMAPHORE, _SEMAPHORE_SIZE
    try:
        size = max(1, int(getattr(settings, "LIBREOFFICE_MAX_CONCURRENCY", 2) or 2))
    except (TypeError, ValueError):
        size = 2
    with _SEM_LOCK:
        if _SEMAPHORE is None or _SEMAPHORE_SIZE != size:
            _SEMAPHORE = threading.BoundedSemaphore(size)
            _SEMAPHORE_SIZE = size
        return _SEMAPHORE


@contextmanager
def _conversion_slot():
    """排队获取转换槽位；等待超时抛出 PdfConversionError 交由调用方回退。"""
    try:
        wait = float(getattr(settings, "LIBREOFFICE_QUEUE_TIMEOUT", 15) or 15)
    except (TypeError, ValueError):
        wait = 15.0
    semaphore = _conversion_semaphore()
    if not semaphore.acquire(timeout=max(0.0, wait)):
        raise PdfConversionError("文档转换繁忙，请稍后重试")
    try:
        yield
    finally:
        semaphore.release()


def _kill_process_group(proc: subprocess.Popen) -> None:
    """超时时杀掉整个进程组，防止 soffice 子进程遗留。"""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.communicate(timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        pass


def _read_tail(handle, limit: int = 4000) -> str:
    """从临时输出文件尾部读取最多 limit 字节并解码，避免把全部输出读入内存。"""
    try:
        handle.flush()
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(0, size - limit))
        data = handle.read(limit)
    except OSError:
        return ""
    if isinstance(data, bytes):
        data = data.decode("utf-8", "replace")
    return (data or "").strip()


def _run_process(command: list[str], seconds: int, env: dict[str, str],
                 label: str, timeout_message: str) -> subprocess.CompletedProcess:
    """在独立进程组中运行 LibreOffice；超时杀掉整个进程组。

    子进程 stdout/stderr 写入临时文件而不是 PIPE：LibreOffice 异常时可能输出
    大量警告，PIPE 会在 communicate() 中全量积压在内存；临时文件只在失败日志
    时读取尾部片段。
    """
    out_file = tempfile.TemporaryFile()
    err_file = tempfile.TemporaryFile()
    try:
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=out_file,
                stderr=err_file,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            raise PdfConversionError("无法启动 LibreOffice：%s" % exc) from exc
        try:
            proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired as exc:
            _kill_process_group(proc)
            logger.error(
                "LibreOffice %s超时：%ss command=%r HOME=%r TMPDIR=%r PATH=%r",
                label, seconds, command, env.get("HOME"), env.get("TMPDIR"),
                env.get("PATH"))
            raise PdfConversionError(timeout_message) from exc
        stdout = _read_tail(out_file)
        stderr = _read_tail(err_file)
        return subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)
    finally:
        out_file.close()
        err_file.close()


def _listing(path: Path) -> str:
    try:
        names = sorted(item.name for item in path.iterdir())
    except OSError as exc:
        return "读取失败(%s)" % exc
    return ",".join(names) if names else "(空)"


def _log_failure(label: str, proc: subprocess.CompletedProcess,
                 command: list[str], out_dir: Path, profile: Path,
                 root: Path, env: dict[str, str]) -> None:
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
        env.get("HOME"),
        env.get("TMPDIR"),
        env.get("XDG_CACHE_HOME"),
        os.environ.get("USER") or os.environ.get("LOGNAME"),
        os.getuid(),
        os.getgid(),
        env.get("PATH"),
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
    with _conversion_slot(), tempfile.TemporaryDirectory(prefix="oa-convert-") as temp_dir:
        root = Path(temp_dir)
        home = root / "home"
        source = root / ("source" + suffix)
        source.write_bytes(data)
        out_dir = root / "out"
        out_dir.mkdir()
        profile = root / "profile"
        profile.mkdir()
        env = _subprocess_env(home)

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
        proc = _run_process(
            command, seconds, env, "单文件转换", "文档转换超时")

        output = out_dir / (source.stem + "." + target)
        if proc.returncode != 0 or not output.exists():
            _log_failure("单文件转换", proc, command, out_dir, profile, root, env)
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
    with _conversion_slot(), tempfile.TemporaryDirectory(prefix="oa-convert-batch-") as temp_dir:
        root = Path(temp_dir)
        home = root / "home"
        out_dir = root / "out"
        out_dir.mkdir()
        profile = root / "profile"
        profile.mkdir()
        env = _subprocess_env(home)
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
        proc = _run_process(
            command, seconds, env, "批量转换", "文档批量转换超时")

        detail = ""
        for order, (index, _data, _suffix) in enumerate(pending):
            output = out_dir / ("source_%04d.%s" % (order, target))
            if not output.exists():
                lines = (proc.stderr or proc.stdout or "").strip().splitlines()
                detail = ("：" + lines[-1]) if lines else ("（返回码 %s）" % proc.returncode)
                break
            results[index] = output.read_bytes()
        if proc.returncode != 0 or any(item is None for item in results):
            _log_failure("批量转换", proc, command, out_dir, profile, root, env)
            detail = detail or ("（返回码 %s）" % proc.returncode)
            raise PdfConversionError("文档批量转换失败" + detail)
        return [item or b"" for item in results]


def convert_to_pdf(data: bytes, suffix: str, timeout: int | None = None) -> bytes:
    """把 DOCX/XLSX/ODT/ODS 字节转成 PDF 字节；失败抛 ``PdfConversionError``。"""
    return convert_format(data, suffix, "pdf", timeout)
