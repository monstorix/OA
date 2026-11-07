"""外部 Office 模板转 PDF（F3）：用 LibreOffice headless 提供浏览器内预览/打印。

只接收系统已经填充好的 .docx/.xlsx 字节，不接收用户任意上传文件。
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

SUPPORTED_SUFFIXES = {".docx", ".xlsx"}


class PdfConversionError(Exception):
    """PDF 转换环境不可用、超时或输出失败。"""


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


def convert_to_pdf(data: bytes, suffix: str, timeout: int | None = None) -> bytes:
    """把 .docx/.xlsx 字节转成 PDF 字节；失败抛 ``PdfConversionError``。"""
    suffix = (suffix or "").lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise PdfConversionError("不支持的文档格式：%s" % (suffix or "未知"))
    binary = _binary()
    if binary is None:
        raise PdfConversionError("当前环境未安装 LibreOffice，无法生成 PDF")

    seconds = timeout or int(getattr(settings, "LIBREOFFICE_TIMEOUT", 60))
    with tempfile.TemporaryDirectory(prefix="oa-pdf-") as temp_dir:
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
            "pdf",
            "--outdir",
            str(out_dir),
            str(source),
        ]
        try:
            proc = subprocess.run(
                command, capture_output=True, text=True, timeout=seconds, check=False)
        except subprocess.TimeoutExpired as exc:
            raise PdfConversionError("PDF 生成超时") from exc

        output = out_dir / (source.stem + ".pdf")
        if proc.returncode != 0 or not output.exists():
            lines = (proc.stderr or proc.stdout or "").strip().splitlines()
            detail = ("：" + lines[-1]) if lines else ""
            raise PdfConversionError("PDF 生成失败" + detail)
        return output.read_bytes()
