"""打印稿纸语义排版：角色、模板样式与署名分页保护。"""

from __future__ import annotations

from io import BytesIO

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

from core.docx_export import html_to_docx
from core.output.docx import build_builtin_docx, fill_docx, inspect_docx
from core.output.typography import apply_print_styles, describe_document


def _fill_builtin(html: str) -> Document:
    data = fill_docx(
        build_builtin_docx("doc"), {}, [], body_html=html, typography="standard")
    return Document(BytesIO(data))


def test_word_paste_font_sizes_are_normalized_by_role():
    result = _fill_builtin(
        '<p><span style="font-size:16pt;font-family:SimSun">【导语】导语</span></p>'
        '<p><span style="font-size:10.5pt">【正文】正文</span></p>'
        '<p>【同期声】现场声音</p>')

    by_text = {p.text: p for p in result.paragraphs}
    lead = by_text["【导语】导语"]
    body = by_text["【正文】正文"]
    sync = by_text["【同期声】现场声音"]
    assert lead.style.name == "OALead"
    assert body.style.name == "OABody"
    assert sync.style.name == "OASync"
    # 粘贴字号被剥离，字号由角色样式统一提供。
    assert all(run.font.size is None for p in (lead, body, sync) for run in p.runs)
    assert lead.style.font.size == body.style.font.size == sync.style.font.size == Pt(14)


def test_signature_is_right_aligned_and_kept_with_previous():
    result = _fill_builtin("<p>正文最后一段</p><p>　　记者/张三</p>")
    body = next(p for p in result.paragraphs if p.text == "正文最后一段")
    signature = next(p for p in result.paragraphs if p.text == "记者/张三")
    assert signature.style.name == "OASignature"
    assert signature.alignment == WD_ALIGN_PARAGRAPH.RIGHT
    assert signature.paragraph_format.first_line_indent == Pt(0)
    assert signature.paragraph_format.keep_together is True
    assert body.paragraph_format.keep_with_next is True


def test_long_wrapped_paragraph_before_signature_is_not_kept_with_next():
    """长段落（自然折行）不能设与下段同页，否则会被整体推到下一页留下大空白。"""
    long_text = "正" * 120
    result = _fill_builtin(f"<p>{long_text}</p><p>记者/张三</p>")
    body = next(p for p in result.paragraphs if p.text == long_text)
    signature = next(p for p in result.paragraphs if p.text == "记者/张三")
    assert signature.style.name == "OASignature"
    assert signature.paragraph_format.keep_together is True
    assert body.paragraph_format.keep_with_next is not True


def test_external_template_role_style_and_margins_are_preserved():
    from docx.enum.style import WD_STYLE_TYPE

    document = Document()
    section = document.sections[0]
    section.left_margin = Cm(1.5)
    section.right_margin = Cm(1.5)
    body_style = document.styles.add_style("OABody", WD_STYLE_TYPE.PARAGRAPH)
    body_style.font.name = "SimSun"
    body_style.font.size = Pt(12)
    body_style.paragraph_format.line_spacing = 1.15
    document.add_paragraph("{body}", style="OABody")
    buffer = BytesIO()
    document.save(buffer)

    data = fill_docx(
        buffer.getvalue(), {}, [],
        body_html='<p><span style="font-size:16pt">正文</span></p>',
        typography="standard")
    result = Document(BytesIO(data))
    paragraph = next(p for p in result.paragraphs if p.text == "正文")
    assert paragraph.style.name == "OABody"
    assert paragraph.style.font.size == Pt(12)
    assert paragraph.style.paragraph_format.line_spacing == 1.15
    assert paragraph.runs[0].font.size is None
    assert result.sections[0].left_margin.cm == pytest.approx(1.5, abs=1e-3)


def test_external_template_without_role_styles_uses_legacy_body():
    document = Document()
    section = document.sections[0]
    section.left_margin = Cm(1.5)
    document.add_paragraph("{body}")
    buffer = BytesIO()
    document.save(buffer)

    data = fill_docx(
        buffer.getvalue(), {}, [],
        body_html='<p><span style="font-size:16pt">正文</span></p>',
        typography="standard")
    result = Document(BytesIO(data))
    paragraph = next(p for p in result.paragraphs if p.text == "正文")
    assert paragraph.runs[0].font.size == Pt(14)
    assert result.sections[0].left_margin.cm == pytest.approx(1.5, abs=1e-3)


def test_external_custom_body_style_is_used_without_oabody():
    from docx.enum.style import WD_STYLE_TYPE

    document = Document()
    custom = document.styles.add_style("MyBody", WD_STYLE_TYPE.PARAGRAPH)
    custom.font.name = "SimSun"
    custom.font.size = Pt(12)
    custom.paragraph_format.line_spacing = 1.25
    document.add_paragraph("{body}", style="MyBody")
    buffer = BytesIO()
    document.save(buffer)

    data = fill_docx(
        buffer.getvalue(), {}, [],
        body_html='<p><span style="font-size:16pt">正文</span></p>',
        typography="standard")
    result = Document(BytesIO(data))
    paragraph = next(p for p in result.paragraphs if p.text == "正文")
    assert paragraph.style.name == "MyBody"
    assert paragraph.style.font.size == Pt(12)
    assert paragraph.style.paragraph_format.line_spacing == 1.25
    assert paragraph.runs[0].font.size is None


def test_template_title_token_removes_duplicate_body_title():
    document = Document()
    document.add_paragraph("{title}")
    document.add_paragraph("{body}")
    buffer = BytesIO()
    document.save(buffer)

    data = fill_docx(
        buffer.getvalue(), {"{title}": "测试标题"}, [],
        body_html="<p>测试标题</p><p>正文</p>", typography="standard")
    texts = [p.text for p in Document(BytesIO(data)).paragraphs if p.text.strip()]
    assert texts.count("测试标题") == 1
    assert "正文" in texts


def test_template_without_title_token_keeps_body_title():
    document = Document()
    document.add_paragraph("{body}")
    buffer = BytesIO()
    document.save(buffer)

    data = fill_docx(
        buffer.getvalue(), {"{title}": "测试标题"}, [],
        body_html="<p>测试标题</p><p>正文</p>", typography="standard")
    texts = [p.text for p in Document(BytesIO(data)).paragraphs if p.text.strip()]
    assert "测试标题" in texts


def test_html_to_docx_removes_title_already_written_as_heading():
    data = html_to_docx(
        "测试标题", "<p>测试标题</p><p>正文</p>", typography="standard")
    texts = [p.text for p in Document(BytesIO(data)).paragraphs if p.text.strip()]
    assert texts.count("测试标题") == 1
    assert "正文" in texts


def test_standard_html_to_docx_uses_role_styles():
    data = html_to_docx(
        "标题",
        '<p><span style="font-size:16pt">【导语】导语</span></p>'
        '<p>【正文】正文</p><p>记者/张三</p>',
        typography="standard")
    result = Document(BytesIO(data))
    assert next(p for p in result.paragraphs if p.text == "【导语】导语").style.name == "OALead"
    assert next(p for p in result.paragraphs if p.text == "【正文】正文").style.name == "OABody"
    signature = next(p for p in result.paragraphs if p.text == "记者/张三")
    assert signature.style.name == "OASignature"
    assert signature.paragraph_format.keep_together is True


def test_inspect_docx_exposes_typography_diagnostics():
    result = inspect_docx(build_builtin_docx("doc"), "doc")
    typography = result["typography"]
    assert typography["mode"] == "template"
    assert typography["body_found"] is True
    assert typography["body_style"] == "OABody"
    assert typography["role_styles"]["OABody"] is True


def test_apply_print_styles_upgrades_old_body_template():
    document = Document()
    document.sections[0].left_margin = Cm(1.5)
    document.add_paragraph("{body}")
    buffer = BytesIO()
    document.save(buffer)

    old = describe_document(Document(BytesIO(buffer.getvalue())))
    assert old["mode"] == "compat"
    assert old["body_found"] is True
    assert old["warnings"]

    upgraded = Document(BytesIO(apply_print_styles(buffer.getvalue())))
    current = describe_document(upgraded)
    assert current["mode"] == "template"
    assert current["body_style"] == "OABody"
    assert current["page"]["left_cm"] == pytest.approx(1.5, abs=1e-3)
    assert current["role_styles"]["OABody"] is True


def test_apply_print_styles_requires_top_level_body():
    document = Document()
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "{body}"
    buffer = BytesIO()
    document.save(buffer)
    with pytest.raises(ValueError):
        apply_print_styles(buffer.getvalue())


def test_colored_word_paste_does_not_break_normalization():
    # 生产稿件常有 rgb()/十六进制颜色；RGBColor 不能被 deepcopy（Python 3.14）。
    result = _fill_builtin(
        '<p><span style="font-size:16pt;color:rgb(255,0,0)">红色正文</span></p>'
        '<p>　　记者/张三</p>')
    body = next(p for p in result.paragraphs if p.text == "红色正文")
    assert body.style.name == "OABody"
    assert body.runs[0].font.color.rgb is None


def test_standard_mode_drops_pasted_page_break_and_blank_blocks():
    result = _fill_builtin(
        '<p>正文</p><p class="docx-page-break"><br></p><p><br></p>')
    texts = [p.text for p in result.paragraphs if p.text.strip()]
    assert "正文" in texts
    # 分页块和空块不应留下额外段落。
    assert texts.count("正文") == 1
    assert all(text.strip() for text in texts)
