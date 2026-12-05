"""DOCX 外部模板引擎：令牌替换、跨 run、条目行克隆、结构检查。"""

from __future__ import annotations

from io import BytesIO

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from core.docx_export import BODY_FONT_PT, LINE_SPACING
from core.output.docx import (
    DocxTemplateError,
    build_builtin_docx,
    fill_docx,
    inspect_docx,
    replace_in_paragraph,
)
from core.output.contracts import (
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


def test_inspect_docx_reports_layout_modes():
    """体检只说明识别结果：列表式预留行、表单式一篇一表。"""
    list_doc = Document()
    table = list_doc.add_table(rows=8, cols=3)
    for row in range(8):
        for col, token in enumerate(["{i_seq}", "{i_title}", "{i_remark}"]):
            table.cell(row, col).text = token
    buffer = BytesIO()
    list_doc.save(buffer)
    layout = inspect_docx(buffer.getvalue(), "rundown")["layout"][0]
    assert layout["mode"] == "list"
    assert layout["reserved_rows"] == 8
    assert layout["per_page"] == 8

    form_doc = Document()
    form = form_doc.add_table(rows=2, cols=2)
    form.cell(0, 0).text = "标题"
    form.cell(0, 1).text = "{i_title}"
    form.cell(1, 0).text = "记者"
    form.cell(1, 1).text = "{i_reporter}"
    buffer = BytesIO()
    form_doc.save(buffer)
    layout = inspect_docx(buffer.getvalue(), "rundown")["layout"][0]
    assert layout["mode"] == "form"
    assert layout["per_page"] == 1


def test_fill_docx_multi_slot_table_outputs_pages():
    """同表左右两个槽位（A5 对切）：一页两篇，超出时复制整表成新页。"""
    doc = Document()
    table = doc.add_table(rows=2, cols=5)
    table.cell(0, 0).text = "{i_title_full}"
    table.cell(0, 1).text = "{i_reporter}"
    table.cell(0, 2).text = ""  # 空列作为左右槽位分隔
    table.cell(0, 3).text = "{i_title_full}"
    table.cell(0, 4).text = "{i_reporter}"
    table.cell(1, 0).text = "{i_gjdate}"
    table.cell(1, 3).text = "{i_gjdate}"

    buffer = BytesIO()
    doc.save(buffer)
    items = [
        {"{i_title_full}": "标题一", "{i_reporter}": "记者一", "{i_gjdate}": "2026-11-05"},
        {"{i_title_full}": "标题二", "{i_reporter}": "记者二", "{i_gjdate}": "2026-11-06"},
        {"{i_title_full}": "标题三", "{i_reporter}": "记者三", "{i_gjdate}": "2026-11-07"},
    ]
    out = fill_docx(buffer.getvalue(), {}, items)

    result = Document(BytesIO(out))
    assert len(result.tables) == 2, "三篇双槽模板应输出两页"
    first, second = result.tables
    assert first.cell(0, 0).text == "标题一"
    assert first.cell(0, 3).text == "标题二"
    assert second.cell(0, 0).text == "标题三"
    assert second.cell(0, 3).text.strip() == "", "空槽应清空而不是保留令牌"
    text = _table_text(result)
    assert "{i_" not in text


def test_fill_docx_single_slot_form_one_page_per_item():
    """多行令牌但只有一个槽位：一篇一表（一页），按篇复制。"""
    doc = Document()
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "标题"
    table.cell(0, 1).text = "{i_title}"
    table.cell(1, 0).text = "记者"
    table.cell(1, 1).text = "{i_reporter}"

    buffer = BytesIO()
    doc.save(buffer)
    out = fill_docx(
        buffer.getvalue(), {},
        [
            {"{i_title}": "头条", "{i_reporter}": "张三"},
            {"{i_title}": "次条", "{i_reporter}": "李四"},
        ],
    )

    result = Document(BytesIO(out))
    assert len(result.tables) == 2, "单槽表单应每篇一页"
    assert result.tables[0].cell(0, 1).text == "头条"
    assert result.tables[1].cell(0, 1).text == "次条"
    assert "{i_" not in _table_text(result)


def test_fill_docx_reserved_list_rows_fill_one_per_row():
    """列表式模板预留多行：一行一项，不足项清空但序号继续，不按篇复制整表。"""
    doc = Document()
    table = doc.add_table(rows=9, cols=3)
    for index, text in enumerate(["序号", "标题", "备注"]):
        table.cell(0, index).text = text
    for row in range(1, 9):
        for index, token in enumerate(["{i_seq}", "{i_title}", "{i_remark}"]):
            table.cell(row, index).text = token

    buffer = BytesIO()
    doc.save(buffer)
    out = fill_docx(
        buffer.getvalue(), {},
        [
            {"{i_seq}": "1", "{i_title}": "头条", "{i_remark}": "一"},
            {"{i_seq}": "2", "{i_title}": "次条", "{i_remark}": "二"},
            {"{i_seq}": "3", "{i_title}": "三条", "{i_remark}": "三"},
        ],
    )

    result = Document(BytesIO(out))
    assert len(result.tables) == 1, "三篇不应复制成三张表"
    rows = result.tables[0].rows
    assert len(rows) == 9, "keep 策略下预留行数不应变化"
    assert [cell.text for cell in rows[1].cells] == ["1", "头条", "一"]
    assert [cell.text for cell in rows[2].cells] == ["2", "次条", "二"]
    assert [cell.text for cell in rows[3].cells] == ["3", "三条", "三"]
    for seq, row in enumerate(rows[4:], start=4):
        assert [cell.text.strip() for cell in row.cells] == [str(seq), "", ""], "空行应继续编号"
    assert "{i_" not in _table_text(result)


def test_fill_docx_trim_removes_unused_reserved_rows():
    doc = Document()
    table = doc.add_table(rows=9, cols=3)
    for row in range(1, 9):
        for index, token in enumerate(["{i_seq}", "{i_title}", "{i_remark}"]):
            table.cell(row, index).text = token

    buffer = BytesIO()
    doc.save(buffer)
    out = fill_docx(
        buffer.getvalue(), {},
        [
            {"{i_seq}": "1", "{i_title}": "头条", "{i_remark}": "一"},
            {"{i_seq}": "2", "{i_title}": "次条", "{i_remark}": "二"},
            {"{i_seq}": "3", "{i_title}": "三条", "{i_remark}": "三"},
        ],
        reserve_policy="trim",
    )

    result = Document(BytesIO(out))
    assert len(result.tables[0].rows) == 4, "trim 应只保留表头 + 实际条目行"
    assert [cell.text for cell in result.tables[0].rows[3].cells] == ["3", "三条", "三"]
    assert "{i_" not in _table_text(result)


def test_fill_docx_list_rows_extend_in_same_table_when_over_reserved():
    """条目超出预留行：在同一张表内续行，而不是复制整表成新页。"""
    doc = Document()
    table = doc.add_table(rows=9, cols=2)
    for row in range(1, 9):
        for index, token in enumerate(["{i_seq}", "{i_title}"]):
            table.cell(row, index).text = token

    buffer = BytesIO()
    doc.save(buffer)
    items = [{"{i_seq}": str(i), "{i_title}": "第%d条" % i} for i in range(1, 11)]
    out = fill_docx(buffer.getvalue(), {}, items)

    result = Document(BytesIO(out))
    assert len(result.tables) == 1, "列表式超出容量应表内续行，不应复制整表"
    rows = result.tables[0].rows
    assert len(rows) == 11
    assert [cell.text for cell in rows[10].cells] == ["10", "第10条"]
    assert "{i_" not in _table_text(result)


def test_fill_docx_keep_with_no_items_keeps_numbered_blank_rows():
    doc = Document()
    table = doc.add_table(rows=4, cols=2)
    for row in range(1, 4):
        for index, token in enumerate(["{i_seq}", "{i_title}"]):
            table.cell(row, index).text = token

    buffer = BytesIO()
    doc.save(buffer)
    out = fill_docx(buffer.getvalue(), {}, [])

    result = Document(BytesIO(out))
    rows = result.tables[0].rows
    assert len(rows) == 4
    assert [row.cells[0].text for row in rows[1:]] == ["1", "2", "3"]
    assert all(row.cells[1].text.strip() == "" for row in rows[1:])


def _table_text(document) -> str:
    parts = []
    for table in document.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)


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
        {"{sitename}": "示例融媒", "{date}": "2026-11-07", "{count}": "2"},
        [],
    )

    result = Document(BytesIO(out))
    assert result.paragraphs[0].text == "示例融媒"
    assert result.sections[0].header.paragraphs[0].text == "2026-11-07"
    assert result.sections[0].footer.paragraphs[0].text == "第 2 篇"


def test_rejects_non_docx():
    with pytest.raises(DocxTemplateError):
        inspect_docx(b"not a docx", "rundown")


def test_builtin_doc_template_inserts_body_blocks():
    data = build_builtin_docx("doc")
    result = inspect_docx(data, "doc")
    assert result["unknown"] == []
    assert result["has_body"] is True
    assert result["has_item"] is False

    body = "<p>第一段正文</p><p>第二段正文</p>"
    filled = fill_docx(
        data, sample_header("doc"), sample_items("doc"), body_html=body)
    document = Document(BytesIO(filled))
    texts = [p.text for p in document.paragraphs]
    assert "第一段正文" in texts
    assert "第二段正文" in texts
    assert scan_tokens("\n".join(texts)) == set()
    assert "审核：" not in "\n".join(texts), "内置稿件模板不应强制稿头字段"


def test_body_placeholder_replaced_in_place():
    document = Document()
    document.add_paragraph("导语：")
    document.add_paragraph("{body}")
    buffer = BytesIO()
    document.save(buffer)

    out = fill_docx(buffer.getvalue(), {"{title}": "标题"}, [], body_html="<p>正文段落</p>")
    result = Document(BytesIO(out))
    assert [p.text for p in result.paragraphs] == ["导语：", "正文段落"]


def test_body_placeholder_with_lead_text_inserts_after():
    document = Document()
    document.add_paragraph("正文：{body}")
    buffer = BytesIO()
    document.save(buffer)

    out = fill_docx(buffer.getvalue(), {}, [], body_html="<p>正文段落</p>")
    result = Document(BytesIO(out))
    assert [p.text for p in result.paragraphs] == ["正文：", "正文段落"]


def test_body_placeholder_inserts_html_table():
    document = Document()
    document.add_paragraph("{body}")
    buffer = BytesIO()
    document.save(buffer)

    out = fill_docx(
        buffer.getvalue(), {}, [], body_html="<table><tr><td>甲</td><td>乙</td></tr></table>")
    result = Document(BytesIO(out))
    assert len(result.tables) == 1
    assert result.tables[0].cell(0, 0).text == "甲"
    assert result.tables[0].cell(0, 1).text == "乙"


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
    for kind in ("rundown", "docform", "doc"):
        for item in sample_items(kind):
            assert set(item) <= known_tokens(kind), "%s 示例令牌越界" % kind


def test_scan_and_unknown_tokens():
    assert scan_tokens("播出日期：{date}，标题{i_title}") == {"{date}", "{i_title}"}
    assert unknown_tokens("rundown", {"{date}", "{dat}"}) == ["{dat}"]
    assert unknown_tokens("docform", {"{i_title_full}", "{i_title}"}) == []


def _fill_body(html: str) -> Document:
    """把 HTML 填入只有 {body} 的模板，返回填充后的文档。"""
    doc = Document()
    doc.add_paragraph("{body}")
    buffer = BytesIO()
    doc.save(buffer)
    return Document(BytesIO(fill_docx(buffer.getvalue(), {}, [], body_html=html)))


def test_body_respects_editor_indent_and_line_height():
    """WangEditor 的 text-indent / line-height / font-size 应写入 Word。"""
    result = _fill_body(
        '<p style="text-indent: 2em; line-height: 1.5;">'
        '<span style="font-size: 19px;">正文</span></p>')
    paragraph = result.paragraphs[0]
    assert paragraph.text == "正文"
    assert paragraph.paragraph_format.first_line_indent == Pt(28)
    assert paragraph.paragraph_format.line_spacing == 1.5
    # Word 字号粒度为 0.5 磅：19px（14.25pt）写入为 14.5pt
    assert paragraph.runs[0].font.size == Pt(14.5)


def test_body_respects_zero_indent_and_alignment():
    """显式 text-indent: 0 不套用默认缩进，对齐与行距按编辑器设置。"""
    result = _fill_body(
        '<p style="text-indent: 0; text-align: right; line-height: 2;">右对齐</p>')
    paragraph = result.paragraphs[0]
    assert paragraph.paragraph_format.first_line_indent == Pt(0)
    assert paragraph.alignment == WD_ALIGN_PARAGRAPH.RIGHT
    assert paragraph.paragraph_format.line_spacing == 2


def test_body_respects_font_family_and_color():
    result = _fill_body(
        '<p><span style="font-family: \'黑体\', SimHei; color: rgb(255, 0, 0);">'
        '红字</span></p>')
    run = result.paragraphs[0].runs[0]
    assert run.font.name == "黑体"
    assert run.font.color.rgb == RGBColor(255, 0, 0)


def test_body_falls_back_to_print_defaults():
    """没有内联样式时仍按打印稿口径：两字缩进、1.8 倍行距、14pt 宋体。"""
    result = _fill_body("<p>普通段落</p>")
    paragraph = result.paragraphs[0]
    assert paragraph.paragraph_format.first_line_indent == Pt(BODY_FONT_PT * 2)
    assert paragraph.paragraph_format.line_spacing == LINE_SPACING
    assert paragraph.runs[0].font.size == Pt(BODY_FONT_PT)

