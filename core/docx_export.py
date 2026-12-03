"""HTML → DOCX 原生导出（python-docx）。

旧实现把稿件包成「Word 兼容 HTML」并命名为 `.doc`（伪装），打开时会触发
Word 的格式提示、也拿不到真正的文档结构。新栈改为生成标准 `.docx`：

- 只覆盖稿件正文实际用到的子集：段落/标题/加粗/斜体/下划线/删除线/换行/
  列表项/简单表格/对齐/段首缩进/行距/字号/字体/颜色；
- 编辑器（WangEditor）写入的内联样式会被解析：`text-indent`、`margin-left`、
  `line-height`、`text-align`、`font-size`、`font-family`、`color`，
  没有显式样式时才回退到打印稿口径（宋体、14pt、1.8 倍行距、段首缩进两字）；
- 图片以「［图片］」占位（不拉取外链，避免导出时访问外部资源）；
- 版面默认沿用打印稿口径：宋体、14pt、1.8 倍行距、段首缩进两字。

对外只有 `html_to_docx()` 一个入口，单篇导出与批量打包共用。
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from core.output.typography import (
    ROLE_BODY,
    ROLE_HEADING,
    ROLE_SIGNATURE,
    STYLE_NAMES,
    ensure_print_styles,
    normalize_print_blocks,
)
from core.output.xml_text import xml_text
from core.semantic_rules import strip_leading_title_blocks

BODY_FONT_PT = 14
TITLE_FONT_PT = 16
LINE_SPACING = 1.8

_HEADING_LEVELS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_BLOCK_TAGS = {"p", "div", "li", "blockquote", "pre", *_HEADING_LEVELS}
_ALIGN_MAP = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "start": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "end": WD_ALIGN_PARAGRAPH.RIGHT,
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
_LENGTH_RE = re.compile(r"^(-?\d+(?:\.\d+)?)\s*(px|pt|em|rem|cm|mm|in|%)?$", re.I)
_RGB_RE = re.compile(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})", re.I)
_HEX_RE = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{6})$", re.I)
# Word 的 1 磅 = 1/72 英寸；CSS 1px = 0.75 磅
_PX_TO_PT = 0.75
_UNIT_TO_PT = {"cm": 28.3465, "mm": 2.83465, "in": 72.0}


def _norm_text(text: str) -> str:
    return _SPACE_RE.sub(" ", _WS_RE.sub(" ", text))


def _style_decls(style: str) -> dict[str, str]:
    """把 `a: b; c: d` 拆成字典；同名后出现的覆盖先出现的（与 CSS 一致）。"""
    decls: dict[str, str] = {}
    for part in (style or "").split(";"):
        if ":" not in part:
            continue
        name, value = part.split(":", 1)
        name = name.strip().lower()
        value = value.strip()
        if name and value:
            decls[name] = value
    return decls


def _length_pt(value: str, base_pt: float = BODY_FONT_PT) -> float | None:
    """CSS 长度 → 磅；`em/rem` 按当前字号换算，百分比不是绝对长度，返回 None。"""
    match = _LENGTH_RE.match((value or "").strip())
    if not match:
        return None
    number = float(match.group(1))
    unit = (match.group(2) or "px").lower()
    if unit == "%":
        return None
    if unit in ("em", "rem"):
        return number * base_pt
    return number * _UNIT_TO_PT.get(unit, _PX_TO_PT)


def _line_spacing(value: str):
    """CSS line-height → python-docx 的 line_spacing（倍数或 Twips/Pt）。"""
    text = (value or "").strip().lower()
    if not text or text == "normal":
        return None
    if text.endswith("%"):
        try:
            return float(text[:-1]) / 100
        except ValueError:
            return None
    if text.endswith(("px", "pt")):
        points = _length_pt(text)
        return Pt(points) if points is not None else None
    try:
        return float(text)
    except ValueError:
        return None


def _color(value: str):
    """CSS 颜色 → RGBColor；无法识别时返回 None（保留默认黑色）。"""
    text = (value or "").strip()
    match = _RGB_RE.search(text)
    if match:
        return RGBColor(*(min(255, int(group)) for group in match.groups()))
    match = _HEX_RE.match(text)
    if not match:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(char * 2 for char in digits)
    return RGBColor(int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))


def _font_name(value: str) -> str | None:
    """取 font-family 的第一项并去掉引号；空值返回 None。"""
    first = (value or "").split(",")[0].strip().strip("'\"")
    return first or None


class _BlockParser(HTMLParser):
    """把稿件 HTML 拆成「块 + 行内片段」，不依赖第三方 HTML 解析库。

    块结构：{"kind": "p"|"h1".."h6"|"li", "align": str, "indent": bool,
             "style": {css 声明}, "runs": [...]}
    run 结构：{"text", "bold", "italic", "underline", "strike",
              "size": pt|None, "font": str|None, "color": RGBColor|None}
    表格单独记在 tables：[[{"runs": [...], "header": bool}, ...], ...]
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict] = []
        self.tables: list[list[list[dict]]] = []
        self._cur: dict | None = None
        self._flags = {"bold": 0, "italic": 0, "underline": 0, "strike": 0}
        self._span_styles: list[dict] = []
        self._handled_blocks: list[str] = []
        self._rows: list[list[dict]] | None = None
        self._cell: dict | None = None

    # ---------- 块 ----------
    def _open_block(self, tag: str, attrs) -> None:
        self._close_block()
        attr_map = dict(attrs)
        style = attr_map.get("style") or ""
        decls = _style_decls(style)
        if "docx-page-break" in (attr_map.get("class") or ""):
            self.blocks.append({"kind": "pagebreak", "align": "", "indent": False,
                                "style": {}, "runs": []})
            return
        align = (decls.get("text-align") or "").strip().lower()
        self._cur = {
            "kind": tag,
            "align": align,
            "indent": "text-indent" not in decls and tag not in _HEADING_LEVELS,
            "style": decls,
            "runs": [],
        }
        self._handled_blocks.append(tag)

    def _close_block(self) -> None:
        if self._cur and self._cur["runs"]:
            self.blocks.append(self._cur)
        self._cur = None

    # ---------- 片段 ----------
    def _run_style(self) -> dict:
        """合并当前 span 栈上的字号/字体/颜色（内层覆盖外层）。"""
        size = None
        font = None
        color = None
        for decls in self._span_styles:
            if "font-size" in decls:
                size = _length_pt(decls["font-size"]) or size
            if "font-family" in decls:
                font = _font_name(decls["font-family"]) or font
            if "color" in decls:
                color = _color(decls["color"]) or color
        return {"size": size, "font": font, "color": color}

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
            **self._run_style(),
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
        if tag == "span":
            self._span_styles.append(_style_decls(dict(attrs).get("style") or ""))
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
        if tag == "span":
            if self._span_styles:
                self._span_styles.pop()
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


def _write_runs(paragraph, runs: list[dict], *, font_pt: float = BODY_FONT_PT,
                inherit: bool = False) -> None:
    """写入行内片段。

    ``inherit=True`` 用于标准稿纸模式：字号/字体/颜色交给段落样式，
    这里只写显式的粗体、斜体、下划线和删除线，避免把模板样式覆盖成
    粘贴稿里的 16pt/10.5pt。
    """
    for run_info in runs:
        # 正文可能带旧库残留的控制字符；写 XML 前统一收敛，避免整篇导出 500
        text = xml_text(run_info["text"])
        if not text:
            continue
        pieces = text.split("\n")
        for index, piece in enumerate(pieces):
            if index:
                paragraph.add_run().add_break()
            if not piece:
                continue
            run = paragraph.add_run(piece)
            if inherit:
                if run_info["bold"]:
                    run.bold = True
                if run_info["italic"]:
                    run.italic = True
                if run_info["underline"]:
                    run.underline = True
                if run_info["strike"]:
                    run.font.strike = True
                continue
            run.bold = run_info["bold"]
            run.italic = run_info["italic"]
            run.underline = run_info["underline"]
            if run_info["strike"]:
                run.font.strike = True
            # 编辑器显式设定的字号/字体/颜色优先，否则沿用打印稿口径。
            # Word 的字号以 0.5 磅为粒度（w:sz 为半磅整数），先四舍五入再写，
            # 否则 19px→14.25pt 会被截成 14pt。
            size_pt = run_info.get("size") or font_pt
            run.font.size = Pt(int(size_pt * 2 + 0.5) / 2)
            font_name = run_info.get("font")
            if font_name:
                run.font.name = font_name
                _set_east_asian(run, font_name)
            else:
                _set_east_asian(run)
            if run_info.get("color") is not None:
                run.font.color.rgb = run_info["color"]


def _parse_html(html: str) -> _BlockParser:
    parser = _BlockParser()
    parser.feed(html or "")
    parser.close()
    parser._close_block()
    return parser


def _style_paragraph(paragraph, block: dict) -> None:
    """按编辑器内联样式设置段落；未声明的项才用打印稿口径。"""
    fmt = paragraph.paragraph_format
    decls = block.get("style") or {}
    spacing = _line_spacing(decls.get("line-height", ""))
    fmt.line_spacing = spacing if spacing is not None else LINE_SPACING
    fmt.space_after = Pt(3)
    align = _ALIGN_MAP.get((block.get("align") or "").strip().lower())
    if align is not None:
        paragraph.alignment = align
    level = _HEADING_LEVELS.get(block["kind"])
    if level:
        fmt.space_before = Pt(6)

    # em/rem 以段落字号换算；编辑器没写字号时按正文 14pt
    declared_pt = _length_pt(decls["font-size"]) if "font-size" in decls else None
    base_pt = declared_pt or BODY_FONT_PT
    indent = None
    if "text-indent" in decls:
        indent = _length_pt(decls["text-indent"], base_pt)
    elif block.get("indent") and block["kind"] in ("p", "div"):
        indent = base_pt * 2
    if indent is not None:
        fmt.first_line_indent = Pt(indent)

    # 左右缩进：WangEditor 的引用/缩进块会写在 margin 或 padding 上
    for key in ("margin-left", "padding-left"):
        left = _length_pt(decls[key], base_pt) if key in decls else None
        if left is not None:
            fmt.left_indent = Pt(left)
            break
    for key in ("margin-right", "padding-right"):
        right = _length_pt(decls[key], base_pt) if key in decls else None
        if right is not None:
            fmt.right_indent = Pt(right)
            break

    if declared_pt is not None:
        font_pt = declared_pt
    else:
        font_pt = BODY_FONT_PT + max(0, 4 - level) if level else BODY_FONT_PT
    _write_runs(paragraph, block["runs"], font_pt=font_pt)


class _StyleResolver:
    """标准稿纸模式的段落样式解析。

    角色样式优先用模板里的 ``OABody/OALead/OASync/OASignature``；
    旧模板没有这些样式时保持 14pt/1.8 的兼容口径，避免批量变版。
    模板作者新增 ``OABody`` 后，正文和角色段落改用模板样式。
    """

    def __init__(self, document, base_style=None, *, standard: bool = False) -> None:
        self.document = document
        self.standard = standard
        self.base_style = base_style or document.styles["Normal"]
        self.styles: dict[str, object] = {}
        for role, name in STYLE_NAMES.items():
            try:
                self.styles[role] = document.styles[name]
            except KeyError:
                continue
        # 旧模板没有标准角色样式时保持 14pt/1.8 的兼容稿纸口径，
        # 避免上线当天所有旧模板版式突变；模板作者建 OABody（或给
        # {body} 指定非 Normal 的正文样式）后即切到模板样式。
        self.use_template_styles = (
            ROLE_BODY in self.styles
            or (self.base_style is not None and self.base_style.name != "Normal")
        )

    def _heading_style(self, block: dict):
        level = _HEADING_LEVELS.get(block.get("kind") or "")
        if not level:
            return None
        try:
            return self.document.styles["Heading %d" % level]
        except KeyError:
            return None

    def _apply_legacy_body(self, paragraph, block: dict) -> None:
        """旧模板兼容：仍用 14pt/1.8/两字缩进，但不再继承粘贴字号。"""
        _style_paragraph(paragraph, block)
        fmt = paragraph.paragraph_format
        role = block.get("role")
        if role == ROLE_SIGNATURE:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            fmt.first_line_indent = Pt(0)
            fmt.keep_together = True
        fmt.widow_control = True
        if block.get("keep_with_next"):
            fmt.keep_with_next = True

    def apply(self, paragraph, block: dict) -> None:
        if not self.standard:
            _style_paragraph(paragraph, block)
            return
        if not self.use_template_styles:
            self._apply_legacy_body(paragraph, block)
            return
        role = block.get("role") or ROLE_BODY
        style = self.styles.get(role) or self.styles.get(ROLE_BODY)
        if role == ROLE_HEADING:
            style = self._heading_style(block) or style
        paragraph.style = style or self.base_style

        fmt = paragraph.paragraph_format
        align = (block.get("align") or "").strip().lower()
        if role == ROLE_SIGNATURE and not align:
            align = "right"
        target_align = _ALIGN_MAP.get(align)
        if target_align is not None:
            paragraph.alignment = target_align

        fmt.widow_control = True
        if block.get("keep_together") or role == ROLE_SIGNATURE:
            fmt.keep_together = True
        if block.get("keep_with_next"):
            fmt.keep_with_next = True
        if role == ROLE_SIGNATURE:
            # Word 粘贴的署名常用空格模拟右对齐；这里交给段落对齐。
            fmt.first_line_indent = Pt(0)

        _write_runs(paragraph, block.get("runs") or [], inherit=True)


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


def _write_blocks(document, blocks: list[dict], tables: list[list[list[dict]]],
                  resolver: _StyleResolver | None = None) -> list:
    """在文档末尾生成正文块，按生成顺序返回 XML 元素。"""
    elements = []
    for block in blocks:
        if block["kind"] == "pagebreak":
            paragraph = document.add_paragraph()
            paragraph.add_run().add_break(WD_BREAK.PAGE)
            elements.append(paragraph._p)
            continue
        paragraph = document.add_paragraph()
        if resolver is not None:
            resolver.apply(paragraph, block)
        else:
            _style_paragraph(paragraph, block)
        elements.append(paragraph._p)
    for rows in tables:
        table = _add_table(document, rows)
        if table is not None:
            elements.append(table._tbl)
    return elements


def _block_text(block: dict) -> str:
    return "".join(run.get("text") or "" for run in (block.get("runs") or []))


def insert_html_blocks(document, html: str, *, anchor=None, after: bool = False,
                       base_style=None, typography: str = "legacy",
                       strip_title: str | None = None) -> list:
    """把 HTML 正文按块插入现有文档。

    ``anchor`` 为空时追加到末尾；否则插到该段落之前（``after=True`` 为之后）。
    ``typography="standard"`` 时启用打印语义归一：剥离粘贴字号，并按模板的
    ``OABody`` 等角色样式排版；旧模板无角色样式时回退兼容稿纸口径。
    ``strip_title`` 非空时，按可插拔语义规则移除开头的重复标题段。
    默认 ``legacy`` 保持旧调用行为。

    段落、标题、列表、分页与简单表格都按原生 Word 结构写入，不做纯文本降级。
    """
    parser = _parse_html(html)
    blocks = strip_leading_title_blocks(parser.blocks, strip_title, _block_text)
    tables = parser.tables
    resolver = None
    if typography == "standard":
        blocks, tables = normalize_print_blocks(blocks, tables)
        resolver = _StyleResolver(document, base_style, standard=True)
    elements = _write_blocks(document, blocks, tables, resolver)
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


def html_to_docx(title: str, html: str, *, header_lines: list[str] | None = None,
                 typography: str = "legacy") -> bytes:
    """把稿件正文 HTML 转成 .docx 字节流。

    title：稿件标题（写入首行，居中加粗）；header_lines：可选的稿件信息行
    （审播单打包时用于标注记者/播出日期等）。
    ``typography="standard"`` 使用打印语义样式；默认 ``legacy`` 保持旧调用行为。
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

    resolver = None
    blocks = strip_leading_title_blocks(parser.blocks, title, _block_text)
    tables = parser.tables
    if typography == "standard":
        ensure_print_styles(document)
        blocks, tables = normalize_print_blocks(blocks, tables)
        resolver = _StyleResolver(
            document, document.styles[STYLE_NAMES[ROLE_BODY]], standard=True)
    _write_blocks(document, blocks, tables, resolver)

    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()
