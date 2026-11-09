"""HTML → DOCX 原生导出（python-docx）。

旧实现把稿件包成「Word 兼容 HTML」并命名为 `.doc`（伪装），打开时会触发
Word 的格式提示、也拿不到真正的文档结构。新栈改为生成标准 `.docx`：

- 只覆盖稿件正文实际用到的子集：段落/标题/加粗/斜体/下划线/删除线/换行/
  列表项/简单表格/对齐/段首缩进；
- 图片以「［图片］」占位（不拉取外链，避免导出时访问外部资源）；
- 版面沿用打印稿口径：宋体、14pt、1.8 倍行距、段首缩进两字。

对外只有 `html_to_docx()` 一个入口，单篇导出与批量打包共用。
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml.ns import qn
from docx.shared import Pt

BODY_FONT_PT = 14
TITLE_FONT_PT = 16
LINE_SPACING = 1.8

_HEADING_LEVELS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_BLOCK_TAGS = {"p", "div", "li", "blockquote", "pre", *_HEADING_LEVELS}
_ALIGN_MAP = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}
_INLINE_FLAGS = {
    "b": "bold", "strong": "bold",
    "i": "italic", "em": "italic",
    "u": "underline", "ins": "underline",
    "s": "strike", "strike": "strike", "del": "strike",
}
_WS_RE = re.compile(r"[\t\r\n]+")
_SPACE_RE = re.compile(r" {2,}")


def _norm_text(text: str) -> str:
    return _SPACE_RE.sub(" ", _WS_RE.sub(" ", text))


class _BlockParser(HTMLParser):
    """把稿件 HTML 拆成「块 + 行内片段」，不依赖第三方 HTML 解析库。

    块结构：{"kind": "p"|"h1".."h6"|"li", "align": str, "indent": bool,
             "runs": [{"text", "bold", "italic", "underline", "strike"}]}
    表格单独记在 tables：[[{"runs": [...], "header": bool}, ...], ...]
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict] = []
        self.tables: list[list[list[dict]]] = []
        self._cur: dict | None = None
        self._flags = {"bold": 0, "italic": 0, "underline": 0, "strike": 0}
        self._handled_blocks: list[str] = []
        self._rows: list[list[dict]] | None = None
        self._cell: dict | None = None

    # ---------- 块 ----------
    def _open_block(self, tag: str, attrs) -> None:
        self._close_block()
        attr_map = dict(attrs)
        if "docx-page-break" in (attr_map.get("class") or ""):
            self.blocks.append({"kind": "pagebreak", "align": "", "indent": False, "runs": []})
            return
        style = attr_map.get("style") or ""
        align = ""
        lowered = style.replace(" ", "").lower()
        for key in ("center", "right", "justify", "left"):
            if f"text-align:{key}" in lowered:
                align = key
                break
        self._cur = {
            "kind": tag,
            "align": align,
            "indent": "text-indent" not in lowered and tag not in _HEADING_LEVELS,
            "runs": [],
        }
        self._handled_blocks.append(tag)

    def _close_block(self) -> None:
        if self._cur and self._cur["runs"]:
            self.blocks.append(self._cur)
        self._cur = None

    # ---------- 片段 ----------
    def _push_run(self, text: str, *, bold=None, italic=None, underline=None, strike=None) -> None:
        target = self._cell["runs"] if self._cell is not None else (self._cur["runs"] if self._cur else None)
        if target is None:
            # 裸文本（无块包裹）：补一个隐式段落
            self._open_block("p", [])
            target = self._cur["runs"]
        target.append({
            "text": text,
            "bold": bool(self._flags["bold"]) or bool(bold),
            "italic": bool(self._flags["italic"]) or bool(italic),
            "underline": bool(self._flags["underline"]) or bool(underline),
            "strike": bool(self._flags["strike"]) or bool(strike),
        })

    # ---------- 解析回调 ----------
    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self._push_run("\n")
            return
        if tag == "img":
            self._push_run("［图片］")
            return
        if tag == "table":
            self._rows = []
            return
        if tag == "tr" and self._rows is not None:
            self._rows.append([])
            return
        if tag in ("td", "th") and self._rows is not None:
            self._cell = {"runs": [], "header": tag == "th"}
            return
        flag = _INLINE_FLAGS.get(tag)
        if flag:
            self._flags[flag] += 1
            return
        if tag in _BLOCK_TAGS:
            self._open_block(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            if self._rows:
                self._rows[-1].append(self._cell)
            self._cell = None
            return
        if tag == "tr":
            return
        if tag == "table":
            if self._rows:
                self.tables.append(self._rows)
            self._rows = None
            return
        flag = _INLINE_FLAGS.get(tag)
        if flag:
            if self._flags[flag] > 0:
                self._flags[flag] -= 1
            return
        if tag in _BLOCK_TAGS:
            self._close_block()

    def handle_data(self, data):
        text = _norm_text(data)
        if text.strip() == "" and not text:
            return
        if text:
            self._push_run(text)


def _set_east_asian(style_or_run, font_name: str = "宋体") -> None:
    """python-docx 不直接支持中文字体，需写入 w:eastAsia。"""
    rpr = style_or_run.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(fonts)
    fonts.set(qn("w:eastAsia"), font_name)


def _write_runs(paragraph, runs: list[dict], *, font_pt: float = BODY_FONT_PT) -> None:
    for run_info in runs:
        text = run_info["text"]
        if not text:
            continue
        pieces = text.split("\n")
        for index, piece in enumerate(pieces):
            if index:
                paragraph.add_run().add_break()
            if not piece:
                continue
            run = paragraph.add_run(piece)
            run.bold = run_info["bold"]
            run.italic = run_info["italic"]
            run.underline = run_info["underline"]
            if run_info["strike"]:
                run.font.strike = True
            run.font.size = Pt(font_pt)
            _set_east_asian(run)


def _parse_html(html: str) -> _BlockParser:
    parser = _BlockParser()
    parser.feed(html or "")
    parser.close()
    parser._close_block()
    return parser


def _style_paragraph(paragraph, block: dict) -> None:
    """按稿件正文口径设置段落样式（与 ``html_to_docx`` 保持一致）。"""
    fmt = paragraph.paragraph_format
    fmt.line_spacing = LINE_SPACING
    fmt.space_after = Pt(3)
    align = _ALIGN_MAP.get(block["align"])
    if align is not None:
        paragraph.alignment = align
    level = _HEADING_LEVELS.get(block["kind"])
    if level:
        fmt.space_before = Pt(6)
    elif block["indent"] and block["kind"] in ("p", "div"):
        fmt.first_line_indent = Pt(BODY_FONT_PT * 2)
    font_pt = BODY_FONT_PT + max(0, 4 - level) if level else BODY_FONT_PT
    _write_runs(paragraph, block["runs"], font_pt=font_pt)


def _add_table(document, rows: list[list[dict]]):
    cols = max((len(row) for row in rows), default=0)
    if not cols:
        return None
    table = document.add_table(rows=len(rows), cols=cols)
    table.style = "Table Grid"
    for row_index, row in enumerate(rows):
        for col_index in range(cols):
            cell = table.cell(row_index, col_index)
            cell.paragraphs[0].paragraph_format.space_after = Pt(0)
            if col_index < len(row):
                cell_info = row[col_index]
                runs = cell_info["runs"]
                if cell_info.get("header"):
                    runs = [{**run, "bold": True} for run in runs]
                _write_runs(cell.paragraphs[0], runs, font_pt=10.5)
    return table


def _write_blocks(document, blocks: list[dict], tables: list[list[list[dict]]]) -> list:
    """在文档末尾生成正文块，按生成顺序返回 XML 元素。"""
    elements = []
    for block in blocks:
        if block["kind"] == "pagebreak":
            paragraph = document.add_paragraph()
            paragraph.add_run().add_break(WD_BREAK.PAGE)
            elements.append(paragraph._p)
            continue
        paragraph = document.add_paragraph()
        _style_paragraph(paragraph, block)
        elements.append(paragraph._p)
    for rows in tables:
        table = _add_table(document, rows)
        if table is not None:
            elements.append(table._tbl)
    return elements


def insert_html_blocks(document, html: str, *, anchor=None, after: bool = False) -> list:
    """把 HTML 正文按块插入现有文档。

    ``anchor`` 为空时追加到末尾；否则插到该段落之前（``after=True`` 为之后）。
    段落、标题、列表、分页与简单表格都按原生 Word 结构写入，不做纯文本降级。
    """
    parser = _parse_html(html)
    elements = _write_blocks(document, parser.blocks, parser.tables)
    if anchor is None:
        return elements
    cursor = anchor._element
    for element in elements:
        if after:
            cursor.addnext(element)
            cursor = element
        else:
            anchor._element.addprevious(element)
    return elements


def html_to_docx(title: str, html: str, *, header_lines: list[str] | None = None) -> bytes:
    """把稿件正文 HTML 转成 .docx 字节流。

    title：稿件标题（写入首行，居中加粗）；header_lines：可选的稿件信息行
    （审播单打包时用于标注记者/播出日期等）。
    """
    parser = _parse_html(html)

    document = Document()
    normal = document.styles["Normal"]
    normal.font.name = "SimSun"
    normal.font.size = Pt(BODY_FONT_PT)
    _set_east_asian(normal)

    heading = document.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    heading.paragraph_format.space_after = Pt(6)
    _write_runs(heading, [{"text": title or "未命名稿件", "bold": True, "italic": False,
                           "underline": False, "strike": False}], font_pt=TITLE_FONT_PT)

    for line in header_lines or []:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(2)
        _write_runs(paragraph, [{"text": line, "bold": False, "italic": False,
                                 "underline": False, "strike": False}], font_pt=10.5)

    _write_blocks(document, parser.blocks, parser.tables)

    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()
