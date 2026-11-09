"""外部 Office 模板转 PDF（F3）：用 LibreOffice headless 提供浏览器内预览/打印。

负责 LibreOffice headless 的文档转换：DOCX/XLSX/ODT/ODS ↔ PDF 及 ODF 互转。
只接收系统内的模板/导出字节，不把用户任意上传文件直接交给转换器。
每次转换使用独立临时目录与独立 UserInstallation，避免并发时 LibreOffice 配置文件锁冲突。
LibreOffice 不可用或超时由调用方回退到直接下载文件，不影响原有导出路径。
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote

from django.conf import settings

SUPPORTED_SUFFIXES = {".docx", ".xlsx", ".odt", ".ods"}
SUPPORTED_TARGETS = {"pdf", "docx", "xlsx", "odt", "ods"}


class PdfConversionError(Exception):
    """文档转换环境不可用、超时或输出失败。"""


def _binary() -> str | None:
    candidates = []
    configured = getattr(settings, "LIBREOFFICE_BIN", "") or ""
    if configured:
        candidates.append(configured)
    candidates.extend(["libreoffice", "soffice"])
    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return found
    return None


def available() -> bool:
    """当前环境是否能生成 PDF；界面据此决定是否展示预览入口。"""
    return _binary() is not None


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
                command, capture_output=True, text=True, timeout=seconds, check=False)
        except subprocess.TimeoutExpired as exc:
            raise PdfConversionError("文档转换超时") from exc

        output = out_dir / (source.stem + "." + target)
        if proc.returncode != 0 or not output.exists():
            lines = (proc.stderr or proc.stdout or "").strip().splitlines()
            detail = ("：" + lines[-1]) if lines else ""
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
                command, capture_output=True, text=True, timeout=seconds, check=False)
        except subprocess.TimeoutExpired as exc:
            raise PdfConversionError("文档批量转换超时") from exc

        detail = ""
        for order, (index, _data, _suffix) in enumerate(pending):
            output = out_dir / ("source_%04d.%s" % (order, target))
            if not output.exists():
                lines = (proc.stderr or proc.stdout or "").strip().splitlines()
                detail = ("：" + lines[-1]) if lines else ""
                break
            results[index] = output.read_bytes()
        if proc.returncode != 0 or any(item is None for item in results):
            raise PdfConversionError("文档批量转换失败" + detail)
        return [item or b"" for item in results]


def convert_to_pdf(data: bytes, suffix: str, timeout: int | None = None) -> bytes:
    """把 DOCX/XLSX/ODT/ODS 字节转成 PDF 字节；失败抛 ``PdfConversionError``。"""
    return convert_format(data, suffix, "pdf", timeout)
