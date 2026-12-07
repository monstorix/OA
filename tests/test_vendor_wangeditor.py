"""本地 vendor 门禁：WangEditor-Next 版本清单、文件指纹与自包含引用。

更新流程见 ``tools/vendor_wangeditor.py``；这里只做离线校验，不访问 npm。
"""

from __future__ import annotations

import hashlib
import json
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "static", "vendor", "wangeditor")
MANIFEST = os.path.join(VENDOR, "VENDOR.json")
TEMPLATES = os.path.join(ROOT, "templates")
REQUIRED = ("index.js", "style.css", "LICENSE")
CDN_RE = re.compile(
    r"https?://(?:cdn\.jsdelivr\.net/npm|unpkg\.com)/(?:@wangeditor-next/editor|wangeditor)", re.I)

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

    assert manifest["package"] == "@wangeditor-next/editor"
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", manifest["version"]), manifest["version"]
    assert manifest["license"] == "MIT"

    for name in REQUIRED:
        info = manifest["files"][name]
        path = os.path.join(VENDOR, name)
        assert os.path.getsize(path) == info["bytes"], name
        assert _sha256(path) == info["sha256"], name

    with open(os.path.join(VENDOR, "index.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert "createEditor" in js and "createToolbar" in js and "wangEditor" in js
    with open(os.path.join(VENDOR, "style.css"), encoding="utf-8") as fh:
        css = fh.read()
    assert "--w-e-textarea-bg-color" in css


def test_templates_do_not_reference_editor_cdn():
    hits: list[str] = []
    for base, _dirs, names in os.walk(TEMPLATES):
        for name in names:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            with open(path, encoding="utf-8", errors="replace") as fh:
                for lineno, line in enumerate(fh, 1):
                    if CDN_RE.search(line):
                        hits.append("%s:%d" % (os.path.relpath(path, ROOT), lineno))
    assert not hits, "模板仍引用外部 WangEditor CDN：%s" % ", ".join(hits)


def test_editor_page_uses_local_vendor():
    path = os.path.join(TEMPLATES, "docs", "form.html")
    with open(path, encoding="utf-8") as fh:
        html = fh.read()
    assert "vendor/wangeditor/index.js" in html
    assert "vendor/wangeditor/style.css" in html


def test_editor_toolbar_is_curated_for_daily_copy():
    """工具栏按日常稿件使用率收敛：高频格式保留，低频入口不再出现。"""
    path = os.path.join(ROOT, "static", "doc_edit.js")
    with open(path, encoding="utf-8") as fh:
        js = fh.read()

    start = js.index("toolbarKeys:")
    depth = 0
    end = start
    for i in range(start, len(js)):
        if js[i] == "[":
            depth += 1
        elif js[i] == "]":
            depth -= 1
            if depth == 0:
                end = i
                break
    config = js[start:end]

    for key in ("emotion", "blockquote", "todo", "codeBlock", "divider",
                "bgColor", "headerSelect", "insertLink", "group-image",
                "group-video", "insertTable"):
        assert key not in config, "低频工具栏键仍在：%s" % key
    for key in ("bold", "underline", "italic", "through", "color", "clearStyle",
                "fontFamily", "fontSize", "lineHeight", "bulletedList",
                "numberedList", "group-indent", "group-justify",
                "undo", "redo", "formatPainter", "fullScreen"):
        assert key in config, "核心工具栏键缺失：%s" % key


def test_editor_toolbar_icons_are_bootstrap_icons():
    """工具栏图标统一走 Bootstrap Icons 的 16×16 SVG path。"""
    with open(os.path.join(ROOT, "static", "doc_edit.js"), encoding="utf-8") as fh:
        js = fh.read()

    icons = set(re.findall(r'^  (\w+): \'<svg viewBox="0 0 16 16">', js, re.M))
    expected = {
        "bold", "underline", "italic", "through", "color", "clearStyle",
        "fontFamily", "fontSize", "lineHeight", "bulletedList", "numberedList",
        "justifyLeft", "justifyCenter", "justifyRight", "justify",
        "indentLeft", "indentRight", "link", "undo", "redo",
        "formatPainter", "fullScreen",
    }
    assert expected <= icons, "缺少图标：%s" % ", ".join(sorted(expected - icons))
    assert "const EDITOR_MENU_ICONS" in js
    assert "MENU_CONF: Object.assign({}, editorIconConf" in js
    assert "iconSvg: EDITOR_ICONS.indentLeft" in js
    assert "iconSvg: EDITOR_ICONS.justify" in js

    with open(os.path.join(ROOT, "static", "app.css"), encoding="utf-8") as fh:
        css = fh.read()
    assert 'button[data-menu-key="fullScreen"]' in css
    assert ".doc-edit .w-e-bar-item button > svg:first-child" in css
    assert "width: 18px" in css
    assert 'button[data-menu-key="color"] > svg:first-child' in css
    assert 'button[data-menu-key="formatPainter"] > svg:first-child' in css
    assert "width: 15px" in css
    assert "font-size: 15px" in css
    assert ".doc-edit .w-e-bar-item > button { min-width: 34px; }" in css
    assert "> i[data-fs-icon]" in css
    assert 'button[data-menu-key="fullScreen"]::before' not in css
    assert "\\f3de" in css
    assert "body.editor-fullscreen .doc-side-col" in css
    assert "body.editor-fullscreen .doc-panel-toggle" in css
    assert "bi bi-arrows-fullscreen" in js
    assert "data-fs-icon" in js
    assert "docSideCol" in js and "side.close()" in js
