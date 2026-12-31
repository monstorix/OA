"""F3 PDF 转换服务：失败路径为单测，真实转换归 integration（需 LibreOffice）。"""

from __future__ import annotations

import shutil
import time
from io import BytesIO

import pytest
from docx import Document

from core import office_pdf

PDF_READY = bool(shutil.which("libreoffice") or shutil.which("soffice"))


def test_rejects_unsupported_suffix():
    with pytest.raises(office_pdf.PdfConversionError):
        office_pdf.convert_to_pdf(b"x", ".txt")


def test_same_format_is_passthrough():
    assert office_pdf.convert_format(b"raw", ".docx", "docx") == b"raw"
    assert office_pdf.convert_format(b"raw", ".odt", "odt") == b"raw"


def test_rejects_unsupported_target():
    with pytest.raises(office_pdf.PdfConversionError):
        office_pdf.convert_format(b"x", ".docx", "html")


def test_convert_many_passthrough_preserves_order():
    items = [(b"first", ".odt"), (b"second", ".odt")]
    assert office_pdf.convert_many(items, "odt") == [b"first", b"second"]


def test_reports_missing_libreoffice(monkeypatch):
    monkeypatch.setattr(office_pdf, "_binary", lambda: None)
    assert office_pdf.available() is False
    with pytest.raises(office_pdf.PdfConversionError) as exc:
        office_pdf.convert_to_pdf(b"x", ".docx")
    assert "LibreOffice" in str(exc.value)


def test_subprocess_env_is_minimal_and_redirected(tmp_path, monkeypatch):
    monkeypatch.setenv("OA_SECRET_KEY", "do-not-leak")
    monkeypatch.setenv("OA_PG_PASSWORD", "do-not-leak")
    env = office_pdf._subprocess_env(tmp_path)
    assert "OA_SECRET_KEY" not in env
    assert "OA_PG_PASSWORD" not in env
    assert env["HOME"] == str(tmp_path)
    assert env["TMPDIR"] == str(tmp_path)
    assert (tmp_path / "cache").is_dir()


def test_run_process_timeout_kills_process_group(tmp_path):
    started = time.monotonic()
    with pytest.raises(office_pdf.PdfConversionError) as exc:
        office_pdf._run_process(
            ["/bin/sh", "-c", "sleep 30"],
            1,
            office_pdf._subprocess_env(tmp_path),
            "单测",
            "文档转换超时",
        )
    assert "超时" in str(exc.value)
    assert time.monotonic() - started < 10


def test_run_process_output_goes_to_file_and_is_tail_truncated(tmp_path):
    proc = office_pdf._run_process(
        ["/bin/sh", "-c", "printf '%0100000d' 0; printf TAIL"],
        10,
        office_pdf._subprocess_env(tmp_path),
        "单测",
        "文档转换超时",
    )
    assert proc.returncode == 0
    assert proc.stdout.endswith("TAIL")
    assert len(proc.stdout) <= 4000


@pytest.mark.integration
@pytest.mark.skipif(not PDF_READY, reason="LibreOffice 未安装")
def test_converts_docx_to_pdf():
    document = Document()
    document.add_paragraph("中文测试")
    buffer = BytesIO()
    document.save(buffer)

    pdf = office_pdf.convert_to_pdf(buffer.getvalue(), ".docx")
    assert pdf.startswith(b"%PDF")
