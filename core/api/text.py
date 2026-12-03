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

# 段首音频标注：覆盖生产库常见写法与几种等价变体。
# 只认段首，正文里提到「同期声」「现场声」不标记。
SYNC_RE = re.compile(
    r"^(?:"
    r"【\s*同期声\s*(?:】|：|:)?"
    r"|（\s*同期声\s*）"
    r"|\(\s*同期声\s*\)"
    r"|同期声\s*[：:]"
    r")"
)
SCENE_RE = re.compile(
    r"^(?:"
    r"【\s*现场声\s*(?:】|：|:)?"
    r"|（\s*现场声\s*）"
    r"|\(\s*现场声\s*\)"
    r"|现场声\s*[：:]"
    r")"
)

# 稿纸角色：与打印稿纸的语义保持一致，字幕客户端据此跳过署名、区分导语。
ROLE_BODY = "body"
ROLE_LEAD = "lead"
ROLE_SYNC = "sync"
ROLE_SCENE = "scene"
ROLE_SIGNATURE = "signature"

LEAD_RE = re.compile(
    r"^(?:"
    r"【\s*导语\s*(?:】|：|:)?"
    r"|（\s*导语\s*）"
    r"|\(\s*导语\s*\)"
    r"|导语\s*[：:]"
    r")"
)
BODY_RE = re.compile(
    r"^(?:"
    r"【\s*正文\s*(?:】|：|:)?"
    r"|（\s*正文\s*）"
    r"|\(\s*正文\s*\)"
    r"|正文\s*[：:]"
    r")"
)
SIGNATURE_RE = re.compile(
    r"^(?:"
    r"[（(]\s*(?:记者|通讯员|作者|编辑|摄像|摄影|来源)\s*(?:[:：]|\s|）|\))"
    r"|(?:记者|通讯员|作者|编辑|摄像|摄影|来源)\s*[/／:：]"
    r")"
)
SIGNATURE_MAX_CHARS = 80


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
    return bool(SYNC_RE.match((text or "").lstrip()))


def has_scene_marker(text: str) -> bool:
    return bool(SCENE_RE.match((text or "").lstrip()))


def _base_role(text: str) -> tuple[str, str]:
    """按段首标记判断角色；返回 `(role, marker)`。"""
    stripped = (text or "").lstrip()
    for pattern, role in (
        (LEAD_RE, ROLE_LEAD),
        (SYNC_RE, ROLE_SYNC),
        (SCENE_RE, ROLE_SCENE),
        (BODY_RE, ROLE_BODY),
    ):
        match = pattern.match(stripped)
        if match:
            return role, match.group(0)
    return ROLE_BODY, ""


def _is_signature(text: str) -> bool:
    """末尾 1–2 段才判断署名，避免正文里的「记者了解到……」被误判。"""
    text = (text or "").strip()
    if not text or len(text) > SIGNATURE_MAX_CHARS:
        return False
    # 正常句子以句号/问号/叹号收尾；署名通常不会。
    if text[-1] in "。！？!?":
        return False
    return bool(SIGNATURE_RE.match(text))


def paragraphs(content: str | None, *, mark_sync: bool = True) -> list[dict]:
    """按块级标签切段，并给出可上屏的语义角色。

    `kind` 面向音频：`normal` / `sync` / `scene`；`role` 更细：
    `lead` / `body` / `sync` / `scene` / `signature`。`marker` 是段首标签原文，
    便于客户端在断句前剥掉标签；`mark_sync=False` 时仍返回 role，但 kind 全部
    退回 normal，保持旧版 `sync=0` 的兼容行为。
    """
    result: list[dict] = []
    for line in html_to_plain(content).split("\n"):
        text = line.strip()
        if not text:
            continue
        role, marker = _base_role(text)
        kind = "normal"
        if mark_sync and role == ROLE_SYNC:
            kind = "sync"
        elif mark_sync and role == ROLE_SCENE:
            kind = "scene"
        result.append({
            "index": len(result) + 1,
            "text": text,
            "kind": kind,
            "role": role,
            "marker": marker,
        })

    # 只从末段向前认连续的署名行；正文中间即使写成“记者/张三”也不改角色。
    for row in reversed(result):
        if row["role"] != ROLE_BODY or not _is_signature(row["text"]):
            break
        row["role"] = ROLE_SIGNATURE
    return result
