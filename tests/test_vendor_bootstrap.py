"""本地 Bootstrap vendor 门禁：版本清单、指纹与自包含引用。

更新流程：从 npm/jsDelivr 下载对应版本的 dist CSS/JS，更新 VENDOR.json，
再跑本文件和 tests/test_frontend_bs6.py。这样避免“文件升了、清单没升”。
"""

from __future__ import annotations

import hashlib
import json
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "static", "vendor", "bootstrap6")
MANIFEST = os.path.join(VENDOR, "VENDOR.json")
BASE = os.path.join(ROOT, "templates", "base_bs6.html")
REQUIRED = ("bootstrap.min.css", "bootstrap.bundle.min.js")

pytestmark = pytest.mark.unit


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_vendor_manifest_matches_files():
    with open(MANIFEST, encoding="utf-8") as fh:
        manifest = json.load(fh)

    assert manifest["package"] == "bootstrap"
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", manifest["version"])
    assert manifest["license"] == "MIT"

    for name in REQUIRED:
        info = manifest["files"][name]
        path = os.path.join(VENDOR, name)
        assert os.path.getsize(path) == info["bytes"], name
        assert _sha256(path) == info["sha256"], name

    with open(os.path.join(VENDOR, "bootstrap.bundle.min.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert "Bootstrap v%s" % manifest["version"] in js


def test_base_template_uses_local_bootstrap():
    with open(BASE, encoding="utf-8") as fh:
        html = fh.read()
    assert "vendor/bootstrap6/bootstrap.min.css" in html
    assert "vendor/bootstrap6/bootstrap.bundle.min.js" in html
    assert "cdn.jsdelivr.net/npm/bootstrap" not in html
    assert "unpkg.com/bootstrap" not in html
