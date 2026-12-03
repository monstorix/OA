"""稿件正文的文本化：HTML → 保留换行的纯文本、段落切分与同期声标记。

为什么不复用 `DocPlain`：那一列是 `regexp_replace` 去掉**所有**标签与空白
（为了全文检索的匹配口径），压成一行且没有空格。字幕软件需要的是可直接
上屏的文本，必须保留段落与词间空格，因此按块级标签在请求时重新剥离。
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

# 这些标签之后/之前断行
BLOCK_TAGS = frozenset({
    "p", "div", "br", "hr",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li", "dl", "dt", "dd",
    "blockquote", "pre", "section", "article", "header", "footer",
    "figure", "figcaption", "table", "thead", "tbody", "tfoot", "tr",
})
# 连同内部文本一起丢弃（与 htmlsan 的 DROP_CONTENT_TAGS 对齐）
DROP_TAGS = frozenset({"script", "style", "head", "title", "noscript", "template"})
CELL_TAGS = frozenset({"td", "th"})

from core.semantic_rules import (
    KIND_NORMAL,
    KIND_SCENE,
    KIND_SYNC,
    ROLE_BODY,
    ROLE_SIGNATURE,
    classify_text,
    has_kind,
    is_signature,
    strip_leading_title_lines,
)


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in DROP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in CELL_TAGS:
            self.parts.append("\t")

    def handle_startendtag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in DROP_TAGS or self.skip_depth:
            return
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in CELL_TAGS:
            self.parts.append("\t")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in DROP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth:
            return
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in CELL_TAGS:
            self.parts.append("\t")

    def handle_data(self, data: str) -> None:
        if not self.skip_depth:
            self.parts.append(data)


def html_to_plain(content: str | None) -> str:
    """条目化纯文本：块级标签换行、表格单元格制表符、保留词间空格。"""
    raw = content or ""
    if not raw.strip():
        return ""
    parser = _Extractor()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:  # noqa: BLE001 —— 解析失败退化为去标签，保证不抛错
        raw = re.sub(r"<[^>]+>", "\n", raw)
        return _normalize(raw.split("\n"))
    return _normalize("".join(parser.parts).split("\n"))


def _normalize(lines) -> str:
    out: list[str] = []
    blank = False
    for line in lines:
        text = line.replace("\xa0", " ").replace("\r", " ").rstrip()
        if text.strip():
            out.append(text)
            blank = False
        elif out and not blank:
            out.append("")
            blank = True
    while out and out[-1] == "":
        out.pop()
    while out and out[0] == "":
        out.pop(0)
    return "\n".join(out)


def has_sync_marker(text: str) -> bool:
    return has_kind(text, KIND_SYNC)


def has_scene_marker(text: str) -> bool:
    return has_kind(text, KIND_SCENE)


def paragraphs(
    content: str | None,
    *,
    mark_sync: bool = True,
    title: str | None = None,
) -> list[dict]:
    """按块级标签切段，并给出可上屏的语义角色。

    `kind` 面向音频：`normal` / `sync` / `scene`；`role` 更细：
    `lead` / `body` / `sync` / `scene` / `signature`。`marker` 是段首标签原文，
    便于客户端在断句前剥掉标签；`mark_sync=False` 时仍返回 role，但 kind 全部
    退回 normal，保持旧版 `sync=0` 的兼容行为。

    `title` 不为空时，按 `config/semantic_rules.toml` 的规则去掉正文开头重复的
    标题段；只检查开头有限个非空块，不删正文后面的同名句子。
    """
    lines = strip_leading_title_lines(html_to_plain(content).split("\n"), title)
    result: list[dict] = []
    for line in lines:
        text = line.strip()
        if not text:
            continue
        kind, role, marker = classify_text(text)
        if not mark_sync and kind in (KIND_SYNC, KIND_SCENE):
            kind = KIND_NORMAL
        result.append({
            "index": len(result) + 1,
            "text": text,
            "kind": kind,
            "role": role,
            "marker": marker,
        })

    # 只从末段向前认连续的署名行；正文中间即使写成“记者/张三”也不改角色。
    for row in reversed(result):
        if row["role"] != ROLE_BODY or not is_signature(row["text"]):
            break
        row["role"] = ROLE_SIGNATURE
    return result
