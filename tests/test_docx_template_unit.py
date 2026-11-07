"""DOCX 外部模板引擎：令牌替换、跨 run、条目行克隆、结构检查。"""

from __future__ import annotations

from io import BytesIO

import pytest
from docx import Document

from core.docx_template import (
    DocxTemplateError,
    build_builtin_docx,
    fill_docx,
    inspect_docx,
    replace_in_paragraph,
)
from core.template_fields import (
    known_tokens,
    sample_header,
    sample_items,
    scan_tokens,
    unknown_tokens,
)

pytestmark = pytest.mark.unit


def test_replace_single_run():
    doc = Document()
    paragraph = doc.add_paragraph()
    paragraph.add_run("播出日期：")
    paragraph.add_run("{date}")
    replace_in_paragraph(paragraph, {"{date}": "2026-11-07"})
    assert paragraph.text == "播出日期：2026-11-07"


def test_replace_across_runs_keeps_other_text():
    doc = Document()
    paragraph = doc.add_paragraph()
    paragraph.add_run("栏")
    paragraph.add_run("目：{da")
    paragraph.add_run("te}")
    replace_in_paragraph(paragraph, {"{date}": "2026-11-07"})
    assert paragraph.text == "栏目：2026-11-07"


def test_unknown_token_left_untouched():
    doc = Document()
    paragraph = doc.add_paragraph()
    paragraph.add_run("{foo} 与 {date}")
    replace_in_paragraph(paragraph, {"{date}": "2026-11-07"})
    assert paragraph.text == "{foo} 与 2026-11-07"


def test_fill_docx_clones_item_row():
    doc = Document()
    doc.add_paragraph("单据：{title}")
    table = doc.add_table(rows=2, cols=3)
    for index, text in enumerate(["序号", "标题", "备注"]):
        table.cell(0, index).text = text
    for index, token in enumerate(["{i_seq}", "{i_title}", "{i_remark}"]):
        table.cell(1, index).text = token

    buffer = BytesIO()
    doc.save(buffer)
    out = fill_docx(
        buffer.getvalue(),
        {"{title}": "今日要闻"},
        [
            {"{i_seq}": "1", "{i_title}": "头条", "{i_remark}": "一"},
            {"{i_seq}": "2", "{i_title}": "次条", "{i_remark}": "二"},
        ],
    )

    result = Document(BytesIO(out))
    assert result.paragraphs[0].text == "单据：今日要闻"
    rows = result.tables[0].rows
    assert len(rows) == 3, "条目行没有按条目数克隆"
    assert [cell.text for cell in rows[1].cells] == ["1", "头条", "一"]
    assert [cell.text for cell in rows[2].cells] == ["2", "次条", "二"]


def test_fill_docx_replaces_header_and_footer():
    doc = Document()
    doc.add_paragraph("{sitename}")
    section = doc.sections[0]
    section.header.paragraphs[0].text = "{date}"
    section.footer.paragraphs[0].text = "第 {count} 篇"

    buffer = BytesIO()
    doc.save(buffer)
    out = fill_docx(
        buffer.getvalue(),
        {"{sitename}": "那坡融媒", "{date}": "2026-11-07", "{count}": "2"},
        [],
    )

    result = Document(BytesIO(out))
    assert result.paragraphs[0].text == "那坡融媒"
    assert result.sections[0].header.paragraphs[0].text == "2026-11-07"
    assert result.sections[0].footer.paragraphs[0].text == "第 2 篇"


def test_rejects_non_docx():
    with pytest.raises(DocxTemplateError):
        inspect_docx(b"not a docx", "rundown")


@pytest.mark.parametrize("kind", ["rundown", "docform"])
def test_builtin_template_tokens_are_known_and_fillable(kind):
    data = build_builtin_docx(kind)
    result = inspect_docx(data, kind)
    assert result["unknown"] == [], "%s 内置模板含未知令牌" % kind
    assert result["has_item"] is True, "%s 内置模板缺少条目行令牌" % kind

    filled = fill_docx(data, sample_header(kind), sample_items(kind))
    text = Document(BytesIO(filled))
    parts = [p.text for p in text.paragraphs]
    for table in text.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    # 内置模板的说明文字含 `{i_*}` 提示，它不是合法令牌；只检查真正未替换的字段令牌。
    assert scan_tokens("".join(parts)) == set(), "%s 试用填充后仍有未替换令牌" % kind


def test_sample_items_match_known_tokens():
    for kind in ("rundown", "docform"):
        for item in sample_items(kind):
            assert set(item) <= known_tokens(kind), "%s 示例令牌越界" % kind


def test_scan_and_unknown_tokens():
    assert scan_tokens("播出日期：{date}，标题{i_title}") == {"{date}", "{i_title}"}
    assert unknown_tokens("rundown", {"{date}", "{dat}"}) == ["{dat}"]
    assert unknown_tokens("docform", {"{i_title_full}", "{i_title}"}) == []
