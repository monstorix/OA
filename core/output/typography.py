"""打印稿纸的语义排版规则。

Word/LO 粘贴进 WangEditor 的正文常带 16pt/10.5pt、SimSun、32pt 首行缩进等
源文档格式。打印时如果逐条照搬，会把「导语 / 正文 / 同期声」排成不同字号，
也会让模板里的正文样式失效。

本模块只做**打印/导出前的语义归一**：

- 按段首标记识别导语、正文、同期声、署名；
- 丢弃粘贴带来的绝对字号、字体、行距、缩进、颜色；
- 保留粗体/斜体/下划线/删除线、标题层级、显式对齐、列表与表格；
- 给末尾署名加分页保护，避免整页只有一行名字。

它不修改数据库里的稿件 HTML；旧稿件在打印时也会经过这里。
"""

from __future__ import annotations

import re

from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from core.api.text import has_sync_marker

ROLE_BODY = "body"
ROLE_LEAD = "lead"
ROLE_SYNC = "sync"
ROLE_SIGNATURE = "signature"
ROLE_HEADING = "heading"

# 模板里的稳定样式 ID；模板作者可在 Word 样式窗格里直接建同名样式。
STYLE_NAMES = {
    ROLE_BODY: "OABody",
    ROLE_LEAD: "OALead",
    ROLE_SYNC: "OASync",
    ROLE_SIGNATURE: "OASignature",
}

LEAD_RE = re.compile(r"^\s*(?:【\s*导语\s*】|导语\s*[：:])")
BODY_RE = re.compile(r"^\s*(?:【\s*正文\s*】|正文\s*[：:])")
SIGNATURE_RE = re.compile(
    r"^\s*(?:"
    r"[（(]\s*(?:记者|通讯员|作者|编辑|摄像|摄影|来源)\s*(?:[:：]|\s|）|\))"
    r"|(?:记者|通讯员|作者|编辑|摄像|摄影|来源)\s*[/／:：]"
    r")"
)
SIGNATURE_MAX_CHARS = 80
_HEADING_KINDS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def block_text(block: dict) -> str:
    """合并一个块的文本；只用于角色判断，不用于输出。"""
    return "".join(run.get("text") or "" for run in (block.get("runs") or []))


def _is_signature(text: str) -> bool:
    text = (text or "").strip()
    if not text or len(text) > SIGNATURE_MAX_CHARS:
        return False
    # 正常句子以句号/问号/叹号收尾；署名通常不会。
    if text[-1] in "。！？!?":
        return False
    return bool(SIGNATURE_RE.match(text))


def _classify(block: dict) -> str:
    if block.get("kind") in _HEADING_KINDS:
        return ROLE_HEADING
    text = block_text(block)
    if LEAD_RE.match(text):
        return ROLE_LEAD
    if has_sync_marker(text):
        return ROLE_SYNC
    if BODY_RE.match(text):
        return ROLE_BODY
    return ROLE_BODY


def _clone_run(run: dict) -> dict:
    """只复制打印需要的字段，避免 deepcopy RGBColor（Python 3.14 不兼容）。"""
    return {
        "text": run.get("text") or "",
        "bold": bool(run.get("bold")),
        "italic": bool(run.get("italic")),
        "underline": bool(run.get("underline")),
        "strike": bool(run.get("strike")),
        "size": None,
        "font": None,
        "color": None,
    }


def _clone_block(block: dict) -> dict:
    return {
        "kind": block.get("kind") or "p",
        "align": block.get("align") or "",
        "indent": False,
        "style": {},
        "runs": [_clone_run(run) for run in (block.get("runs") or [])],
        "keep_with_next": False,
        "keep_together": False,
    }


def _clone_tables(tables: list[list[list[dict]]]) -> list[list[list[dict]]]:
    return [
        [
            [
                {**cell, "runs": [_clone_run(run) for run in (cell.get("runs") or [])]}
                for cell in row
            ]
            for row in rows
        ]
        for rows in tables
    ]


def normalize_print_blocks(
    blocks: list[dict], tables: list[list[list[dict]]]
) -> tuple[list[dict], list[list[list[dict]]]]:
    """把解析后的块归一为打印语义块。

    返回新对象，不修改调用方传入的 parser 结果；标准打印和旧兼容模式可以
    共用同一份 HTML 解析结果而不互相污染。
    """
    kept: list[dict] = []
    for source in blocks:
        if source.get("kind") == "pagebreak":
            # 正文里的粘贴分页符不属于稿纸版式；分页交给模板和分页保护。
            continue
        block = _clone_block(source)
        if not block_text(block).strip():
            continue
        kept.append(block)

    for block in kept:
        block["role"] = _classify(block)

    # 只看末尾 1–2 个非空块，避免把正文中的“记者了解到……”误判为署名。
    for pos in range(max(0, len(kept) - 2), len(kept)):
        block = kept[pos]
        if block.get("role") != ROLE_BODY:
            continue
        if not _is_signature(block_text(block)):
            continue
        block["role"] = ROLE_SIGNATURE
        block["align"] = "right"
        block["keep_together"] = True
        # 让 Word/LO 至少把前一段的最后一行与署名放在同一页。
        if pos > 0:
            kept[pos - 1]["keep_with_next"] = True
        # 署名用模板的右对齐/段前距，去掉 Word 粘贴的前置空格。
        for run in block.get("runs") or []:
            run["text"] = (run.get("text") or "").lstrip(" \t\r\n\u00a0\u3000")
            if run["text"]:
                break

    return kept, _clone_tables(tables)



def _set_east_asia(style, font_name: str = "宋体") -> None:
    rpr = style.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    fonts.set(qn("w:eastAsia"), font_name)


def _ensure_style(document, name: str, *, size: float, first_indent: bool,
                  align=None, space_before: float = 0,
                  space_after: float = 3) -> None:
    try:
        style = document.styles[name]
    except KeyError:
        style = document.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    style.font.name = "SimSun"
    style.font.size = Pt(size)
    _set_east_asia(style)
    fmt = style.paragraph_format
    # 显式磅值比“1.8 倍”更容易在 Word/LO 之间得到一致行高。
    fmt.line_spacing = Pt(round(size * 1.8 * 2) / 2)
    fmt.space_before = Pt(space_before)
    fmt.space_after = Pt(space_after)
    fmt.first_line_indent = Pt(size * 2) if first_indent else Pt(0)
    fmt.widow_control = True
    if align is not None:
        fmt.alignment = align


def ensure_print_styles(document) -> None:
    """为没有外部模板的文稿建立标准稿纸样式。

    外部模板已有同名样式时保持原样，不覆盖模板作者的设置；这样模板可以
    只建 `{body}` 并使用 Normal，也可以完整建四套角色样式。
    """
    _ensure_style(document, STYLE_NAMES[ROLE_BODY], size=14, first_indent=True)
    _ensure_style(document, STYLE_NAMES[ROLE_LEAD], size=14, first_indent=True)
    _ensure_style(document, STYLE_NAMES[ROLE_SYNC], size=14, first_indent=True)
    _ensure_style(
        document, STYLE_NAMES[ROLE_SIGNATURE], size=14, first_indent=False,
        align=WD_ALIGN_PARAGRAPH.RIGHT, space_before=6, space_after=0)
