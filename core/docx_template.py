"""DOCX 外部模板：令牌替换、条目行克隆、示例模板生成。"""

from __future__ import annotations

import copy
import io
import re
import zipfile

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from docx.text.paragraph import Paragraph

from core.template_fields import TOKEN_RE, scan_tokens, unknown_tokens

MAX_UNCOMPRESSED = 60 * 1024 * 1024
MAX_RATIO = 120


class DocxTemplateError(ValueError):
    pass


def _run_spans(runs) -> list[tuple[int, int, int]]:
    spans = []
    offset = 0
    for index, run in enumerate(runs):
        text = run.text or ""
        if text:
            spans.append((offset, offset + len(text), index))
            offset += len(text)
    return spans


def _span_at(spans, offset: int):
    for start, end, index in spans:
        if start <= offset < end:
            return start, end, index
    return None


def replace_in_paragraph(paragraph, values: dict[str, str]) -> None:
    """替换段落令牌；跨 run 时只合并令牌所在片段，保留其余 run 的格式。"""
    runs = paragraph.runs
    if not runs:
        return
    full = "".join(run.text or "" for run in runs)
    matches = [
        (match.start(), match.end(), values[match.group(0)])
        for match in TOKEN_RE.finditer(full)
        if match.group(0) in values
    ]
    if not matches:
        return
    spans = _run_spans(runs)
    if not spans:
        return
    for start, end, replacement in reversed(matches):
        start_span = _span_at(spans, start)
        end_span = _span_at(spans, end - 1)
        if start_span is None or end_span is None:
            continue
        start_offset, _, start_index = start_span
        end_offset, _, end_index = end_span
        local_start = start - start_offset
        local_end = end - end_offset
        start_run = runs[start_index]
        if start_index == end_index:
            text = start_run.text or ""
            start_run.text = text[:local_start] + replacement + text[local_end:]
            continue
        start_run.text = (start_run.text or "")[:local_start] + replacement
        for index in range(start_index + 1, end_index):
            runs[index].text = ""
        end_run = runs[end_index]
        end_run.text = (end_run.text or "")[local_end:]


def _replace_paragraphs(paragraphs, values: dict[str, str]) -> None:
    for paragraph in paragraphs:
        replace_in_paragraph(paragraph, values)


def _walk_tables(tables, header_values: dict[str, str],
                 item_values: list[dict[str, str]]) -> None:
    for table in tables:
        if not item_values:
            _replace_table(table, header_values, item_values)
            continue
        marker_row = None
        for row in table._tbl.tr_lst:
            text = "".join(node.text or "" for node in row.iter(qn("w:t")))
            if re.search(r"\{i_[A-Za-z0-9_]+\}", text):
                marker_row = row
                break
        if marker_row is None:
            _replace_table(table, header_values, item_values)
            continue
        template_row = copy.deepcopy(marker_row)
        children = list(table._tbl)
        insert_at = children.index(marker_row)
        for row in list(table._tbl.tr_lst):
            text = "".join(node.text or "" for node in row.iter(qn("w:t")))
            if re.search(r"\{i_[A-Za-z0-9_]+\}", text):
                table._tbl.remove(row)
        for values in item_values or [{}]:
            new_row = copy.deepcopy(template_row)
            table._tbl.insert(insert_at, new_row)
            insert_at += 1
            for paragraph_element in new_row.iter(qn("w:p")):
                replace_in_paragraph(Paragraph(paragraph_element, None), values)
        for row in table._tbl.tr_lst:
            for cell in row.iter(qn("w:tc")):
                _replace_node_paragraphs(cell, header_values)


def _replace_table(table, header_values: dict[str, str],
                   item_values: list[dict[str, str]]) -> None:
    for row in table._tbl.tr_lst:
        for cell in row.iter(qn("w:tc")):
            _replace_node_paragraphs(cell, header_values)


def _replace_node_paragraphs(node, values: dict[str, str]) -> None:
    for paragraph_element in node.iter(qn("w:p")):
        replace_in_paragraph(Paragraph(paragraph_element, None), values)


def _process_section(section, header_values, item_values) -> None:
    for container in (
        section.header, section.footer,
        section.first_page_header, section.first_page_footer,
        section.even_page_header, section.even_page_footer,
    ):
        _replace_paragraphs(container.paragraphs, header_values)
        _walk_tables(container.tables, header_values, item_values)


def fill_docx(data: bytes, header_values: dict[str, str],
              item_values: list[dict[str, str]]) -> bytes:
    """把模板字节流填充为结果 DOCX；不改动原文件。"""
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 —— 统一转成可读错误
        raise DocxTemplateError("文件不是有效的 DOCX 文档") from exc
    _walk_tables(document.tables, header_values, item_values)
    _replace_paragraphs(document.paragraphs, header_values)
    for section in document.sections:
        _process_section(section, header_values, item_values)
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def scan_docx(data: bytes) -> set[str]:
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise DocxTemplateError("文件不是有效的 DOCX 文档") from exc
    tokens: set[str] = set()
    parts = ["".join(p.text for p in document.paragraphs)]
    for table in document.tables:
        for row in table._tbl.tr_lst:
            parts.append("".join(node.text or "" for node in row.iter(qn("w:t"))))
    for section in document.sections:
        for container in (section.header, section.footer):
            parts.append("".join(p.text for p in container.paragraphs))
    return scan_tokens("\n".join(parts))


def inspect_docx(data: bytes, kind: str) -> dict:
    """上传前检查：ZIP 结构/解压体积、令牌、条目行。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            if "word/document.xml" not in names:
                raise DocxTemplateError("文件不是 Word DOCX（缺少 word/document.xml）")
            total = sum(info.file_size for info in archive.infolist())
            compressed = max(1, sum(info.compress_size for info in archive.infolist()))
            if total > MAX_UNCOMPRESSED or total / compressed > MAX_RATIO:
                raise DocxTemplateError("DOCX 解压体积异常，已拒绝")
    except DocxTemplateError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise DocxTemplateError("文件不是有效的 DOCX（ZIP 结构损坏）") from exc
    tokens = scan_docx(data)
    return {
        "tokens": tokens,
        "unknown": unknown_tokens(kind, tokens),
        "has_item": any(token.startswith("{i_") for token in tokens),
        "count": len(tokens),
    }


def build_builtin_docx(kind: str) -> bytes:
    """生成带令牌的内置 Word 模板，供下载后改版式。"""
    document = Document()
    section = document.sections[0]
    if kind == "rundown":
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width, section.page_height = section.page_height, section.page_width
    section.left_margin = Cm(2)
    section.right_margin = Cm(2)

    title = document.add_paragraph()
    title.alignment = 1
    run = title.add_run("{sitename} " + ("播出串联单" if kind == "rundown" else "审播单"))
    run.bold = True
    run.font.size = Pt(16)

    subtitle = document.add_paragraph()
    if kind == "rundown":
        subtitle.add_run("播出日期：{date}    星期：{weekday}    栏目：{col}    总时长：{totdur}")
        document.add_paragraph(
            "单据标题：{title}    条目数：{count}    制单：{creator}    生成：{generated_at}")
        headers = ["序号", "栏目", "标题", "记者", "时长", "来源", "备注"]
        tokens = ["{i_seq}", "{i_colname}", "{i_title}", "{i_reporter}",
                  "{i_duration}", "{i_source}", "{i_remark}"]
        widths = [1.2, 2.6, 9.0, 2.2, 1.8, 2.4, 3.2]
    else:
        subtitle.add_run("生成日期：{date}    共 {count} 篇    模板：{tplname}    生成：{generated_at}")
        headers = ["序号", "标题", "记者", "播出日期", "类型", "标签", "状态"]
        tokens = ["{i_seq}", "{i_title}", "{i_reporter}", "{i_gjdate}",
                  "{i_type}", "{i_tags}", "{i_status}"]
        widths = [1.2, 9.0, 2.2, 2.6, 2.0, 3.4, 2.2]

    table = document.add_table(rows=2, cols=len(headers))
    table.style = "Table Grid"
    for index, text in enumerate(headers):
        table.cell(0, index).text = text
        table.cell(0, index).paragraphs[0].runs[0].bold = True
        table.cell(0, index).width = Cm(widths[index])
    for index, token in enumerate(tokens):
        table.cell(1, index).text = token
        table.cell(1, index).width = Cm(widths[index])

    document.add_paragraph("说明：条目行保留一行 {i_*} 令牌即可，系统会按条目数复制；"
                           "其余版式（字体、列宽、页边距）可自行调整。")
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()
