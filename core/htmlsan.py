"""轻量 HTML 白名单清洗：稿件正文渲染前的最后一道闸。

为什么需要：稿件正文是作者用富文本编辑器写的 **HTML**，多处页面按原样输出
（检索预览、审播单打印、编辑页回填）。旧库没有清洗环节，于是「作者写入
`<img onerror=...>` → 编辑/管理员打开即执行」是真实的存储型 XSS 路径：
预览弹层虽然有 `sandbox=""` iframe 兜底，但直接打开 `/docs/<id>/preview/`
或打印页时并没有。

为什么不用 bleach：项目依赖保持精简（requirements 里 bleach 仍是注释状态）。
这里只做「白名单重建」：保留编辑器会产出的常见标签，丢弃脚本/事件属性/危险 URL，
实现短小、行为可预测，且不引入新依赖。

用法：
    from core import htmlsan
    content = htmlsan.clean(doc.content or "")
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

# 编辑器（WangEditor）与历史内容里常见的排版标签
ALLOWED_TAGS = frozenset({
    "p", "br", "div", "span", "hr",
    "strong", "b", "em", "i", "u", "s", "del", "ins", "sub", "sup", "mark", "small",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li", "dl", "dt", "dd",
    "blockquote", "pre", "code",
    "table", "caption", "thead", "tbody", "tfoot", "tr", "th", "td", "colgroup", "col",
    "img", "a", "figure", "figcaption",
})

# 这些标签连同内部文本一起丢弃（不能只丢标签，否则脚本正文会变成可见文字）
DROP_CONTENT_TAGS = frozenset({"script", "style", "iframe", "object", "embed", "template", "noscript"})

VOID_TAGS = frozenset({"br", "hr", "img", "col"})

ALLOWED_ATTRS = {
    "a": {"href", "title", "target", "rel"},
    "img": {"src", "alt", "width", "height"},
    "td": {"colspan", "rowspan", "width", "align"},
    "th": {"colspan", "rowspan", "width", "align"},
    "table": {"width", "cellspacing", "cellpadding", "border", "align"},
    "col": {"width", "span"},
    "colgroup": {"span"},
    "ol": {"start", "type"},
}
# 所有标签都允许的排版属性（编辑器大量使用内联样式）
COMMON_ATTRS = {"class", "style"}

SAFE_URL = re.compile(r"^\s*(?:https?://|mailto:|tel:|/(?!/)|#)", re.IGNORECASE)
BAD_STYLE = re.compile(
    r"expression\s*\(|javascript:|vbscript:|url\s*\(|@import"
    r"|position\s*:\s*(?:fixed|sticky)|z-index\s*:|behavior\s*:|-moz-binding",
    re.IGNORECASE,
)
DATA_IMAGE = re.compile(r"^data:image/(?:png|jpe?g|gif|webp);base64,", re.IGNORECASE)


def _safe_url(value: str, is_img: bool) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch == "\\" for ch in text):
        return ""
    if text.startswith("//"):
        return ""
    if is_img and DATA_IMAGE.match(text):
        return text          # 允许位图 data URI；SVG（可带脚本）不放行
    if SAFE_URL.match(text):
        return text
    return ""


class _Cleaner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip_depth = 0

    # ---------------------------------------------------------------- 标签
    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in DROP_CONTENT_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth or tag not in ALLOWED_TAGS:
            return
        self.out.append("<%s%s>" % (tag, self._attrs(tag, attrs)))

    def handle_startendtag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in DROP_CONTENT_TAGS:
            return
        if self.skip_depth or tag not in ALLOWED_TAGS:
            return
        self.out.append("<%s%s>" % (tag, self._attrs(tag, attrs)))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in DROP_CONTENT_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth or tag not in ALLOWED_TAGS or tag in VOID_TAGS:
            return
        self.out.append("</%s>" % tag)

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        self.out.append(html.escape(data, quote=False))

    # ---------------------------------------------------------------- 属性
    def _attrs(self, tag: str, attrs) -> str:
        allowed = ALLOWED_ATTRS.get(tag, set()) | COMMON_ATTRS
        parts: list[str] = []
        for raw_name, raw_value in attrs:
            name = (raw_name or "").lower()
            value = raw_value if raw_value is not None else ""
            if name not in allowed:
                continue
            if name.startswith("on"):
                continue
            if name in ("href", "src"):
                value = _safe_url(value, is_img=(tag == "img"))
                if not value:
                    continue
            elif name == "style":
                if BAD_STYLE.search(value):
                    continue
            elif name in ("target",) and value == "_blank":
                parts.append('target="_blank"')
                parts.append('rel="noopener noreferrer"')
                continue
            elif name == "rel" and any(p.startswith('rel="') for p in parts):
                continue
            parts.append('%s="%s"' % (name, html.escape(value, quote=True)))
        return "".join(" " + part for part in parts)


def clean(content: str | None) -> str:
    """返回清洗后的 HTML；输入为空时返回空串。"""
    raw = content or ""
    if not raw:
        return ""
    parser = _Cleaner()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:  # noqa: BLE001 —— 清洗失败宁可退化为纯文本，也不能放行原串
        return html.escape(re.sub(r"<[^>]+>", " ", raw), quote=False)
    return "".join(parser.out)
