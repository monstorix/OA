"""storage 组迁入（纯逻辑部分）：正文 HTML 白名单清洗。"""

from __future__ import annotations

import pytest

from core import htmlsan

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("raw,want", [
    ("<p>hi</p><script>alert(1)</script>", "<p>hi</p>"),
    ("<img src=x onerror=alert(1)>", "<img>"),
    ('<a href="javascript:alert(1)">x</a>', "<a>x</a>"),
    ('<p style="background:url(http://evil)">x</p>', "<p>x</p>"),
    ('<iframe src="//evil"></iframe><p>ok</p>', "<p>ok</p>"),
])
def test_sanitizer_rejects_scripts_events_and_pseudo_protocols(raw, want):
    assert htmlsan.clean(raw) == want


def test_sanitizer_keeps_layout():
    keep = ('<p style="text-align:center"><strong>标题</strong>'
            '<a href="https://x" target="_blank">链</a></p>')
    kept = htmlsan.clean(keep)
    assert "<strong>" in kept and "text-align:center" in kept and "rel=\"noopener" in kept


@pytest.mark.parametrize("raw,want", [
    ('<a href="//evil.example/x">x</a>', "<a>x</a>"),
    ('<img src="//evil.example/p.png">', "<img>"),
    ('<a href="\\\\evil.example/x">x</a>', "<a>x</a>"),
    ('<a href="https://ok.example/x">x</a>', '<a href="https://ok.example/x">x</a>'),
])
def test_sanitizer_rejects_protocol_relative_and_backslash_urls(raw, want):
    assert htmlsan.clean(raw) == want


@pytest.mark.parametrize("style", [
    "position: fixed; top: 0",
    "z-index: 9999",
    "background: url(https://evil.example/x)",
    "behavior: url(x.htc)",
])
def test_sanitizer_drops_unsafe_inline_styles(style):
    assert htmlsan.clean('<p style="%s">x</p>' % style) == "<p>x</p>"
