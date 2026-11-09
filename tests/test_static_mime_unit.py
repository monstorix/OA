"""静态资源 MIME：PDF.js 的 ESM/WASM 必须被识别为可执行类型。"""

from __future__ import annotations

import mimetypes

import pytest

pytestmark = pytest.mark.unit


def test_pdfjs_module_and_wasm_mime():
    assert mimetypes.guess_type("pdf.min.mjs")[0] in (
        "text/javascript", "application/javascript")
    assert mimetypes.guess_type("pdf.worker.min.mjs")[0] in (
        "text/javascript", "application/javascript")
    assert mimetypes.guess_type("jbig2.wasm")[0] == "application/wasm"
