"""DOCX 外部模板：令牌替换、条目行克隆、示例模板生成。"""

from __future__ import annotations

import copy
import io
import re
import zipfile

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from docx.text.paragraph import Paragraph

from core.docx_export import insert_html_blocks
from core.output.contracts import TOKEN_RE, scan_tokens, unknown_tokens
from core.output.templates import RESERVE_KEEP, RESERVE_TRIM
from core.output.layout import is_list_rows, row_signature
from core.output.typography import (
    ROLE_BODY,
    STYLE_NAMES,
    describe_document,
    ensure_print_styles,
)
from core.output.xml_text import xml_text
from core.semantic_rules import load_rules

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
        (match.start(), match.end(), xml_text(values[match.group(0)]))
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
            start_run.text = xml_text(text[:local_start] + replacement + text[local_end:])
            continue
        start_run.text = xml_text((start_run.text or "")[:local_start] + replacement)
        for index in range(start_index + 1, end_index):
            runs[index].text = ""
        end_run = runs[end_index]
        end_run.text = xml_text((end_run.text or "")[local_end:])


def _replace_paragraphs(paragraphs, values: dict[str, str]) -> None:
    for paragraph in paragraphs:
        replace_in_paragraph(paragraph, values)


ITEM_TOKEN_RE = re.compile(r"\{i_[A-Za-z0-9_]+\}")


def _node_text(node) -> str:
    return "".join(text.text or "" for text in node.iter(qn("w:t")))


def _row_cells(tr) -> list[tuple[int, object, int, int]]:
    """返回一行内的 (单元格序号, 单元格, 起始网格列, 结束网格列)。"""
    cells = []
    start = 0
    for index, tc in enumerate(tr.findall(qn("w:tc"))):
        tc_pr = tc.find(qn("w:tcPr"))
        span = 1
        if tc_pr is not None:
            span_el = tc_pr.find(qn("w:gridSpan"))
            if span_el is not None:
                try:
                    span = max(1, int(span_el.get(qn("w:val")) or 1))
                except ValueError:
                    span = 1
        cells.append((index, tc, start, start + span - 1))
        start += span
    return cells


def _line_bands(used: set[int]) -> dict[int, int]:
    """把连续占用行/列归为一个带；空行/空列可作为槽位分隔线。"""
    bands: dict[int, int] = {}
    index = -1
    previous = None
    for line in sorted(used):
        if previous is None or line != previous + 1:
            index += 1
        bands[line] = index
        previous = line
    return bands


def _table_slots(table) -> tuple[list[list[dict]], set[str], set[int]]:
    """识别表内多个填充区域（槽位），不绑定单据类型。

    槽位边界由模板自身的空行/空列推断：先按占用行列分带，再把令牌单元格
    归到 (行带, 列带)。返回 (槽位, 表内条目令牌, 令牌所在行)。
    """
    cells: list[dict] = []
    for row_index, tr in enumerate(table._tbl.tr_lst):
        for tc_index, tc, start, end in _row_cells(tr):
            tokens = set(ITEM_TOKEN_RE.findall(_node_text(tc)))
            if tokens:
                cells.append({"row": row_index, "tc": tc_index,
                              "start": start, "end": end, "tokens": tokens})
    if not cells:
        return [], set(), set()

    used_rows: set[int] = set()
    used_cols: set[int] = set()
    for row_index, tr in enumerate(table._tbl.tr_lst):
        for _, tc, start, end in _row_cells(tr):
            if _node_text(tc).strip():
                used_rows.add(row_index)
                used_cols.update(range(start, end + 1))
    row_band = _line_bands(used_rows)
    col_band = _line_bands(used_cols)

    groups: dict[tuple[int, int], list[dict]] = {}
    for cell in cells:
        key = (row_band.get(cell["row"], -1), col_band.get(cell["start"], -1))
        groups.setdefault(key, []).append(cell)
    slots = sorted(groups.values(), key=lambda group: (group[0]["row"], group[0]["start"]))
    tokens = set().union(*(cell["tokens"] for cell in cells))
    rows = {cell["row"] for cell in cells}
    return slots, tokens, rows


def _listify_slots(slots: list[list[dict]]) -> list[list[dict]]:
    """列表式模板：同一槽位内连续多行且每行令牌排布相同，则拆成一行一槽。

    这样预留多行的列表模板按条目数逐行填充；否则整张表会被当成"一篇的版式"、
    按篇复制成多页，每页的预留行都被同一项填满。
    """
    result: list[list[dict]] = []
    for group in slots:
        by_row: dict[int, list[dict]] = {}
        for cell in group:
            by_row.setdefault(cell["row"], []).append(cell)
        rows = sorted(by_row)
        if not rows:
            continue

        def signature(row):
            return row_signature(
                (cell["start"], tuple(sorted(cell["tokens"])))
                for cell in by_row[row]
            )

        if is_list_rows(rows, signature):
            result.extend(by_row[row] for row in rows)
        else:
            result.append(group)
    return result


def _fill_slot(table_element, group: list[dict], values: dict[str, str]) -> None:
    trs = table_element.tr_lst
    for cell in group:
        tc = trs[cell["row"]].findall(qn("w:tc"))[cell["tc"]]
        _replace_node_paragraphs(tc, values)


def _insert_table_page(template_tbl, parent, previous):
    """在 previous 之后插入分页符和 template_tbl 的副本，返回副本元素。"""
    break_p = OxmlElement("w:p")
    run = OxmlElement("w:r")
    br = OxmlElement("w:br")
    br.set(qn("w:type"), "page")
    run.append(br)
    break_p.append(run)
    parent.insert(parent.index(previous) + 1, break_p)
    copy_tbl = copy.deepcopy(template_tbl)
    parent.insert(parent.index(previous) + 2, copy_tbl)
    return copy_tbl


def _fill_table_pages(table, header_values: dict[str, str],
                      item_values: list[dict[str, str]], slots: list[list[dict]],
                      tokens: set[str], allow_clone: bool) -> None:
    """按槽位填充一张表；条目多于槽位时复制整表成新页，空槽清空令牌。"""
    page_slots = len(slots)
    pages = 1 if not item_values else max(1, (len(item_values) + page_slots - 1) // page_slots)
    if not allow_clone:
        pages = 1
    blank = {token: "" for token in tokens}
    parent = table._tbl.getparent()
    template_tbl = copy.deepcopy(table._tbl)  # 未填充的原始表，供后续页复制
    target = table._tbl
    for page in range(pages):
        if page > 0:
            target = _insert_table_page(template_tbl, parent, target)
        _replace_node_paragraphs(target, header_values)
        for slot_index, group in enumerate(slots):
            index = page * page_slots + slot_index
            values = item_values[index] if index < len(item_values) else blank
            _fill_slot(target, group, values)


def _blank_values(tokens: set[str], seq: int) -> dict[str, str]:
    """空行值：条目令牌清空；模板有 {i_seq} 时继续编号，保留空行但不断号。"""
    values = {token: "" for token in tokens}
    if "{i_seq}" in values:
        values["{i_seq}"] = str(seq)
    return values


def _fill_list_rows(table, header_values: dict[str, str],
                    item_values: list[dict[str, str]], reserve_policy: str,
                    allow_clone: bool = True) -> None:
    """列表式模板：在同一张表内按条目数/预留行数增删行。

    ``keep`` 保留模板预留行，未填条目清空并继续编号；``trim`` 删除未用预留行。
    页眉页脚不增删行，只填已有行，避免破坏模板版式。
    """
    marker_rows = [
        row for row in table._tbl.tr_lst
        if ITEM_TOKEN_RE.search(_node_text(row))
    ]
    if not marker_rows:
        _replace_table(table, header_values)
        return
    reserved = len(marker_rows)
    if not allow_clone:
        target = reserved
    elif reserve_policy == RESERVE_TRIM:
        target = len(item_values)
    else:
        target = max(len(item_values), reserved)
    tokens: set[str] = set()
    for row in marker_rows:
        tokens |= set(ITEM_TOKEN_RE.findall(_node_text(row)))
    while len(marker_rows) > target:
        table._tbl.remove(marker_rows.pop())
    while len(marker_rows) < target:
        new_row = copy.deepcopy(marker_rows[-1])
        marker_rows[-1].addnext(new_row)
        marker_rows.append(new_row)
    for index, row in enumerate(marker_rows):
        values = (
            item_values[index]
            if index < len(item_values)
            else _blank_values(tokens, index + 1)
        )
        for paragraph_element in row.iter(qn("w:p")):
            replace_in_paragraph(Paragraph(paragraph_element, None), values)
    _replace_table(table, header_values)


def _replace_table(table, header_values: dict[str, str]) -> None:
    for row in table._tbl.tr_lst:
        for cell in row.iter(qn("w:tc")):
            _replace_node_paragraphs(cell, header_values)


def _walk_tables(tables, header_values: dict[str, str],
                 item_values: list[dict[str, str]], allow_clone: bool = True,
                 reserve_policy: str = RESERVE_KEEP) -> None:
    """按表处理：连续单行令牌走列表式；多行/多区域走槽位式（一篇一槽/一页多篇）。"""
    items = list(item_values or [])
    infos = []
    for table in tables:
        slots, tokens, token_rows = _table_slots(table)
        slots = _listify_slots(slots)
        infos.append((table, slots, tokens, token_rows))

    last_slot = max((index for index, info in enumerate(infos) if info[1]), default=-1)
    cursor = 0
    for index, (table, slots, tokens, token_rows) in enumerate(infos):
        if not slots:
            _replace_table(table, header_values)
            continue
        one_row = all(len({cell["row"] for cell in group}) == 1 for group in slots)
        slot_rows = [group[0]["row"] for group in slots]
        list_like = (
            one_row
            and len(set(slot_rows)) == len(slot_rows)
            and max(slot_rows) - min(slot_rows) + 1 == len(slot_rows)
        )
        if list_like:
            # 列表式：所有条目行在同一张表内，按策略续行或删行。
            if index == last_slot:
                batch = items[cursor:]
                cursor = len(items)
            else:
                batch = items[cursor:cursor + len(slots)]
                cursor += len(batch)
            _fill_list_rows(table, header_values, batch, reserve_policy, allow_clone)
            continue
        if index == last_slot:
            batch = items[cursor:]
            cursor = len(items)
        else:
            batch = items[cursor:cursor + len(slots)]
            cursor += len(batch)
        _fill_table_pages(table, header_values, batch, slots, tokens, allow_clone)


def _replace_node_paragraphs(node, values: dict[str, str]) -> None:
    for paragraph_element in node.iter(qn("w:p")):
        replace_in_paragraph(Paragraph(paragraph_element, None), values)


def _process_section(section, header_values, item_values, reserve_policy) -> None:
    for container in (
        section.header, section.footer,
        section.first_page_header, section.first_page_footer,
        section.even_page_header, section.even_page_footer,
    ):
        _replace_paragraphs(container.paragraphs, header_values)
        _walk_tables(container.tables, header_values, item_values,
                     allow_clone=False, reserve_policy=reserve_policy)


def _insert_body(document, body_html: str | None,
                 typography: str = "legacy",
                 strip_title: str | None = None) -> None:
    """把 ``{body}`` 所在段落替换为稿件正文块。

    占位段只有 ``{body}`` 时，正文块占据它的位置并删除空段；占位段还有其他
    内容时，正文块紧随其后，避免吞掉用户自己写的引导语。

    ``typography="standard"`` 时正文继承占位段的样式（或模板的 OABody），
    不再用程序里写死的字号/行距覆盖模板。
    ``strip_title`` 由调用方仅在模板确实有标题令牌时传入，避免模板没有标题
    区域时误删正文开头的标题段。
    """
    if body_html is None:
        return
    # 只处理正文顶层的 {body} 段落：这里的 Paragraph 有 document part，
    # 才能读到占位段真实样式（表格/页眉里的 {body} 不属于稿纸正文）。
    targets = [paragraph for paragraph in document.paragraphs
               if "{body}" in "".join(run.text or "" for run in paragraph.runs)]
    for paragraph in targets:
        base_style = paragraph.style
        replace_in_paragraph(paragraph, {"{body}": ""})
        parent = paragraph._element.getparent()
        if "".join(run.text or "" for run in paragraph.runs).strip():
            insert_html_blocks(
                document, body_html, anchor=paragraph, after=True,
                base_style=base_style, typography=typography,
                strip_title=strip_title)
        else:
            insert_html_blocks(
                document, body_html, anchor=paragraph,
                base_style=base_style, typography=typography,
                strip_title=strip_title)
            if parent is not None:
                parent.remove(paragraph._element)


def fill_docx(data: bytes, header_values: dict[str, str],
              item_values: list[dict[str, str]],
              reserve_policy: str = RESERVE_KEEP,
              body_html: str | None = None,
              typography: str = "legacy") -> bytes:
    """把模板字节流填充为结果 DOCX；不改动原文件。

    ``body_html`` 仅稿件模板使用：命中 ``{body}`` 的段落按块插入正文；
    为 None 时不做块级插入，保持其他单据的既有行为。
    ``typography="standard"`` 时按打印稿纸语义归一正文并继承模板样式。
    """
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 —— 统一转成可读错误
        raise DocxTemplateError("文件不是有效的 DOCX 文档") from exc

    # 标题令牌只由模板决定：模板有标题区域时才隐藏正文里重复的标题段；
    # 模板没有标题令牌，正文开头的标题可能正是用户想保留的内容。
    template_tokens = _document_tokens(document)
    rules = load_rules()
    title_tokens = set(rules.title.tokens)
    strip_title = None
    if rules.title.enabled and (template_tokens & title_tokens):
        for token in rules.title.tokens:
            value = (header_values.get(token) or "").strip()
            if value:
                strip_title = value
                break

    _walk_tables(document.tables, header_values, item_values,
                 reserve_policy=reserve_policy)
    _replace_paragraphs(document.paragraphs, header_values)
    for section in document.sections:
        _process_section(section, header_values, item_values, reserve_policy)
    _insert_body(document, body_html, typography, strip_title=strip_title)
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def _document_tokens(document) -> set[str]:
    parts = ["".join(p.text for p in document.paragraphs)]
    for table in document.tables:
        for row in table._tbl.tr_lst:
            parts.append("".join(node.text or "" for node in row.iter(qn("w:t"))))
    for section in document.sections:
        for container in (
            section.header, section.footer,
            section.first_page_header, section.first_page_footer,
            section.even_page_header, section.even_page_footer,
        ):
            parts.append("".join(p.text for p in container.paragraphs))
            for table in container.tables:
                for row in table._tbl.tr_lst:
                    parts.append("".join(
                        node.text or "" for node in row.iter(qn("w:t"))))
    return scan_tokens("\n".join(parts))


def scan_docx(data: bytes) -> set[str]:
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise DocxTemplateError("文件不是有效的 DOCX 文档") from exc
    return _document_tokens(document)


def _table_layout(table, index: int) -> dict:
    """体检：说明引擎如何理解这张表，不修改模板。"""
    slots, tokens, token_rows = _table_slots(table)
    slots = _listify_slots(slots)
    if not slots:
        return {"table": index, "mode": "header", "slots": 0,
                "reserved_rows": 0, "per_page": 0, "tokens": []}
    one_row = all(len({cell["row"] for cell in group}) == 1 for group in slots)
    slot_rows = [group[0]["row"] for group in slots]
    list_like = (
        one_row
        and len(set(slot_rows)) == len(slot_rows)
        and max(slot_rows) - min(slot_rows) + 1 == len(slot_rows)
    )
    if list_like:
        mode, per_page = "list", len(slots)
    elif len(slots) == 1:
        mode, per_page = "form", 1
    else:
        mode, per_page = "slots", len(slots)
    return {
        "table": index,
        "mode": mode,
        "slots": len(slots),
        "reserved_rows": len(token_rows),
        "per_page": per_page,
        "tokens": sorted(tokens),
    }


def inspect_docx(data: bytes, kind: str) -> dict:
    """上传前检查：ZIP 结构/解压体积、令牌、条目行与版式诊断。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            if "word/document.xml" not in names:
                raise DocxTemplateError("文件不是有效的 DOCX（缺少 word/document.xml）")
            total = sum(info.file_size for info in archive.infolist())
            compressed = max(1, sum(info.compress_size for info in archive.infolist()))
            if total > MAX_UNCOMPRESSED or total / compressed > MAX_RATIO:
                raise DocxTemplateError("DOCX 解压体积异常，已拒绝")
    except DocxTemplateError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise DocxTemplateError("文件不是有效的 DOCX（ZIP 结构损坏）") from exc
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise DocxTemplateError("文件不是有效的 DOCX 文档") from exc
    tokens = _document_tokens(document)
    return {
        "tokens": tokens,
        "unknown": unknown_tokens(kind, tokens),
        "has_item": any(token.startswith("{i_") for token in tokens),
        "has_body": "{body}" in tokens,
        "count": len(tokens),
        "layout": [_table_layout(table, index + 1)
                   for index, table in enumerate(document.tables)],
        "typography": describe_document(document),
    }


def _build_builtin_doc_docx() -> bytes:
    """稿件单篇模板：用户可整行删除不需要的稿头字段。"""
    document = Document()
    ensure_print_styles(document)
    section = document.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(2)
    section.right_margin = Cm(2)

    title = document.add_paragraph()
    title.alignment = 1
    run = title.add_run("{title}")
    run.bold = True
    run.font.size = Pt(16)

    meta = document.add_paragraph()
    meta.add_run("记者：{reporter}    播出日期：{gjdate}    类型：{doctype}    "
                 "状态：{status}    标签：{tags}")
    document.add_paragraph("{body}", style=STYLE_NAMES[ROLE_BODY])
    document.add_paragraph(
        "说明：正文占位符会按原稿件正文的段落、标题、列表与表格插入；不需要的稿头"
        "字段可整行删除，系统不会强制添加打印头。")

    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def build_builtin_docx(kind: str) -> bytes:
    """生成带令牌的内置 Word 模板，供下载后改版式。"""
    if kind == "doc":
        return _build_builtin_doc_docx()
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
