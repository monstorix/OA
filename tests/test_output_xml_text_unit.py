"""输出层 XML 合法性：脏控制字符不能让整份 DOCX 导出失败。"""

from __future__ import annotations

from io import BytesIO

import pytest
from docx import Document

from core.docx_export import html_to_docx
from core.output.docx import build_builtin_docx
from core.output.pipeline import render_docx
from core.output.sources import Source
from core.output.xml_text import xml_text

pytestmark = pytest.mark.unit


def _docx_text(data: bytes) -> str:
    document = Document(BytesIO(data))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)


def test_xml_text_keeps_layout_chars_and_replaces_invalid():
    assert xml_text("a\tb\nc") == "a\tb\nc"
    assert xml_text("a\x00b\x0bc\x7fd\ufffee\ud800f") == "a b c d e f"
    assert xml_text(None) == ""


def test_docform_items_with_control_chars_do_not_crash():
    """复现生产报错：模板值带 C0 控制字符时 lxml 会拒绝写入。"""
    header = {
        "{sitename}": "站", "{date}": "2026-11-13", "{count}": "1",
        "{tplname}": "", "{generated_at}": "2026-11-13 10:00",
    }
    items = [{
        "{i_seq}": "1",
        "{i_title}": "标题\x0b尾巴",
        "{i_reporter}": "记者\x1f",
        "{i_gjdate}": "2026-11-13",
        "{i_type}": "标准",
        "{i_tags}": "标签\x00",
        "{i_status}": "未审",
    }]
    data = render_docx(Source("docform", header, items), build_builtin_docx("docform"))
    text = _docx_text(data)
    assert "标题 尾巴" in text
    assert "记者" in text
    assert "标签" in text


def test_body_html_with_control_chars_do_not_crash():
    data = html_to_docx("标题", "<p>正文\x0c尾巴</p>")
    assert "正文 尾巴" in _docx_text(data)
