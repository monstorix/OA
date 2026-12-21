"""公众号排版渲染：把稿件正文 HTML 转成可粘贴到公众号编辑器的内联样式 HTML。

约束：
- 纯本地、零依赖，不访问网络；只用标准库解析与重建 HTML。
- 不信任输入属性：只输出固定白名单标签、固定预设样式与经过校验的链接。
- 图片无法在内网环境下被公众号抓取，统一渲染为占位提示，需人工在公众号后台重传。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from html.parser import HTMLParser

from core import semantic_rules
from core.semantic_rules import (
    ROLE_BODY,
    ROLE_LEAD,
    ROLE_SCENE,
    ROLE_SIGNATURE,
    ROLE_SYNC,
)

DEFAULT_PRESET = "standard"

PRESETS: dict[str, dict[str, str]] = {
    "standard": {
        "label": "标准图文",
        "description": "正文 16px、1.75 行距、蓝色小标题，适合政务与日常资讯。",
        "container": "font-size:16px;line-height:1.75;color:#333333;letter-spacing:0.5px;word-break:break-word;",
        "title": "margin:0 0 24px;font-size:24px;line-height:1.4;font-weight:700;color:#1f2d3d;",
        "p": "margin:0 0 1em;text-align:justify;",
        "quote_p": "margin:0 0 .6em;text-align:justify;",
        "lead": "margin:0 0 1em;font-size:17px;line-height:1.8;color:#1f2d3d;font-weight:700;text-align:justify;",
        "sync": "margin:0 0 1em;padding:8px 12px;background-color:#f5f7fa;border-left:3px solid #9bb7d4;font-size:15px;line-height:1.7;color:#444444;",
        "scene": "margin:0 0 1em;font-size:15px;line-height:1.7;color:#555555;font-style:italic;text-align:justify;",
        "signature": "margin:1.2em 0 0;font-size:13px;color:#7a869a;text-align:right;",
        "h2": "margin:1.6em 0 .8em;padding-left:10px;border-left:4px solid #2f6fb3;font-size:20px;line-height:1.4;font-weight:700;color:#1f2d3d;",
        "h3": "margin:1.4em 0 .6em;font-size:18px;line-height:1.45;font-weight:700;color:#1f2d3d;",
        "h4": "margin:1.2em 0 .5em;font-size:16px;line-height:1.5;font-weight:700;color:#2f3b4a;",
        "blockquote": "margin:1em 0;padding:12px 14px;background:#f5f7fa;border-left:3px solid #9bb7d4;color:#555555;",
        "ul": "margin:0 0 1em;padding-left:1.5em;",
        "ol": "margin:0 0 1em;padding-left:1.5em;",
        "li": "margin:.35em 0;",
        "strong": "font-weight:700;color:#1f2d3d;",
        "em": "font-style:italic;",
        "u": "text-decoration:underline;",
        "s": "text-decoration:line-through;",
        "sub": "font-size:78%;vertical-align:sub;",
        "sup": "font-size:78%;vertical-align:super;",
        "mark": "background:#fff3b0;color:#333333;",
        "small": "font-size:13px;color:#7a869a;",
        "code": "padding:1px 4px;background:#f2f4f7;border-radius:3px;font-size:90%;font-family:Menlo,Consolas,monospace;",
        "pre": "margin:1em 0;padding:12px;background:#f6f8fa;border-radius:4px;overflow-x:auto;font-size:88%;line-height:1.6;white-space:pre-wrap;",
        "a": "color:#2f6fb3;text-decoration:underline;",
        "table": "width:100%;border-collapse:collapse;margin:1em 0;font-size:14px;",
        "th": "border:1px solid #cfd8e3;padding:6px 8px;background:#f2f6fb;font-weight:700;text-align:left;vertical-align:top;",
        "td": "border:1px solid #cfd8e3;padding:6px 8px;text-align:left;vertical-align:top;",
        "img": "display:inline-block;margin:.2em 0;padding:8px 10px;border:1px dashed #b8c7dc;background:#f7faff;color:#6b7c93;font-size:14px;line-height:1.5;",
        "hr": "border:0;border-top:1px solid #dcdfe6;margin:1.6em 0;",
        "figcaption": "margin:.4em 0 1em;font-size:13px;line-height:1.5;color:#7a869a;text-align:center;",
    },
    "magazine": {
        "label": "杂志排版",
        "description": "正文 16px、1.9 行距、居中标题，适合人物、专栏与深度稿。",
        "container": "font-size:16px;line-height:1.9;color:#2c3e50;letter-spacing:0.6px;word-break:break-word;",
        "title": "margin:0 0 28px;font-size:25px;line-height:1.45;font-weight:700;color:#1f2d3d;text-align:center;",
        "p": "margin:0 0 1.1em;text-align:justify;",
        "quote_p": "margin:0 0 .7em;text-align:center;",
        "lead": "margin:0 0 1.1em;font-size:17px;line-height:1.85;color:#1f2d3d;font-weight:600;text-align:justify;",
        "sync": "margin:1em 0;padding:10px 14px;background-color:#faf7f2;border-left:3px solid #c8a165;font-size:15px;line-height:1.75;color:#444444;",
        "scene": "margin:1em 0;font-size:15px;line-height:1.8;color:#4b4b4b;text-align:center;",
        "signature": "margin:1.2em 0 0;font-size:13px;color:#7a869a;text-align:right;",
        "h2": "margin:1.8em 0 1em;padding:0 0 6px;border-bottom:2px solid #c8a165;font-size:21px;line-height:1.4;font-weight:700;color:#1f2d3d;text-align:center;",
        "h3": "margin:1.5em 0 .7em;font-size:18px;line-height:1.45;font-weight:700;color:#1f2d3d;",
        "h4": "margin:1.3em 0 .5em;font-size:16px;line-height:1.5;font-weight:700;color:#2f3b4a;",
        "blockquote": "margin:1.2em 0;padding:14px 18px;background:#faf7f2;border-left:3px solid #c8a165;color:#555555;",
        "ul": "margin:0 0 1.1em;padding-left:1.5em;",
        "ol": "margin:0 0 1.1em;padding-left:1.5em;",
        "li": "margin:.4em 0;",
        "strong": "font-weight:700;color:#1f2d3d;",
        "em": "font-style:italic;",
        "u": "text-decoration:underline;",
        "s": "text-decoration:line-through;",
        "sub": "font-size:78%;vertical-align:sub;",
        "sup": "font-size:78%;vertical-align:super;",
        "mark": "background:#fff3b0;color:#333333;",
        "small": "font-size:13px;color:#7a869a;",
        "code": "padding:1px 4px;background:#f2f4f7;border-radius:3px;font-size:90%;font-family:Menlo,Consolas,monospace;",
        "pre": "margin:1em 0;padding:12px;background:#f6f8fa;border-radius:4px;overflow-x:auto;font-size:88%;line-height:1.6;white-space:pre-wrap;",
        "a": "color:#8a6d3b;text-decoration:underline;",
        "table": "width:100%;border-collapse:collapse;margin:1em 0;font-size:14px;",
        "th": "border:1px solid #d9cbb4;padding:6px 8px;background:#faf7f2;font-weight:700;text-align:left;vertical-align:top;",
        "td": "border:1px solid #d9cbb4;padding:6px 8px;text-align:left;vertical-align:top;",
        "img": "display:inline-block;margin:.2em 0;padding:8px 10px;border:1px dashed #d9cbb4;background:#faf7f2;color:#7a6a52;font-size:14px;line-height:1.5;",
        "hr": "border:0;border-top:1px solid #e4dccd;margin:1.8em 0;",
        "figcaption": "margin:.4em 0 1em;font-size:13px;line-height:1.5;color:#7a869a;text-align:center;",
    },
    "brief": {
        "label": "简报风格",
        "description": "正文 15px、1.7 行距、紧凑小标题，适合通知与信息简报。",
        "container": "font-size:15px;line-height:1.7;color:#333333;letter-spacing:0.3px;word-break:break-word;",
        "title": "margin:0 0 20px;font-size:22px;line-height:1.4;font-weight:700;color:#1f2d3d;",
        "p": "margin:0 0 .85em;text-align:justify;",
        "quote_p": "margin:0 0 .5em;text-align:justify;",
        "lead": "margin:0 0 .9em;padding:4px 8px;background-color:#eef4fb;font-size:16px;line-height:1.7;color:#1f2d3d;font-weight:600;",
        "sync": "margin:.8em 0;padding:6px 10px;background-color:#f5f7fa;border-left:3px solid #9bb7d4;font-size:14px;line-height:1.65;color:#444444;",
        "scene": "margin:.8em 0;font-size:14px;line-height:1.7;color:#555555;font-style:italic;",
        "signature": "margin:1em 0 0;font-size:12px;color:#7a869a;text-align:right;",
        "h2": "margin:1.4em 0 .6em;padding:4px 8px;background:#eef4fb;border-left:3px solid #2f6fb3;font-size:18px;line-height:1.4;font-weight:700;color:#1f2d3d;",
        "h3": "margin:1.2em 0 .5em;font-size:16px;line-height:1.45;font-weight:700;color:#1f2d3d;",
        "h4": "margin:1em 0 .4em;font-size:15px;line-height:1.5;font-weight:700;color:#2f3b4a;",
        "blockquote": "margin:.9em 0;padding:9px 12px;background:#f5f7fa;border-left:3px solid #9bb7d4;color:#555555;",
        "ul": "margin:0 0 .85em;padding-left:1.4em;",
        "ol": "margin:0 0 .85em;padding-left:1.4em;",
        "li": "margin:.25em 0;",
        "strong": "font-weight:700;color:#1f2d3d;",
        "em": "font-style:italic;",
        "u": "text-decoration:underline;",
        "s": "text-decoration:line-through;",
        "sub": "font-size:78%;vertical-align:sub;",
        "sup": "font-size:78%;vertical-align:super;",
        "mark": "background:#fff3b0;color:#333333;",
        "small": "font-size:12px;color:#7a869a;",
        "code": "padding:1px 4px;background:#f2f4f7;border-radius:3px;font-size:90%;font-family:Menlo,Consolas,monospace;",
        "pre": "margin:.9em 0;padding:10px;background:#f6f8fa;border-radius:4px;overflow-x:auto;font-size:88%;line-height:1.55;white-space:pre-wrap;",
        "a": "color:#2f6fb3;text-decoration:underline;",
        "table": "width:100%;border-collapse:collapse;margin:.9em 0;font-size:13px;",
        "th": "border:1px solid #cfd8e3;padding:5px 7px;background:#f2f6fb;font-weight:700;text-align:left;vertical-align:top;",
        "td": "border:1px solid #cfd8e3;padding:5px 7px;text-align:left;vertical-align:top;",
        "img": "display:inline-block;margin:.2em 0;padding:7px 9px;border:1px dashed #b8c7dc;background:#f7faff;color:#6b7c93;font-size:13px;line-height:1.5;",
        "hr": "border:0;border-top:1px solid #dcdfe6;margin:1.4em 0;",
        "figcaption": "margin:.4em 0 .9em;font-size:12px;line-height:1.5;color:#7a869a;text-align:center;",
    },
}

SAFE_URL = re.compile(r"^\s*(?:https?:|mailto:|tel:|/|#)", re.IGNORECASE)
DROP_CONTENT_TAGS = frozenset({
    "script", "style", "iframe", "object", "embed", "template", "noscript",
})
VOID_TAGS = frozenset({"br", "hr", "img", "col"})
BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "header", "footer", "aside", "main",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "ul", "ol", "li",
    "pre", "figure", "figcaption", "hr", "table", "thead", "tbody", "tfoot",
    "tr", "td", "th", "dl", "dt", "dd",
})
CONTAINER_TAGS = frozenset({
    "div", "section", "article", "header", "footer", "aside", "main", "figure",
})
INLINE_TAGS = frozenset({
    "strong", "b", "em", "i", "u", "s", "del", "ins", "sub", "sup", "mark",
    "small", "code", "a", "span", "br", "img",
})

STYLE_KEYS = frozenset({
    "container", "title", "p", "lead", "sync", "scene", "signature", "quote_p",
    "h2", "h3", "h4", "blockquote", "ul", "ol", "li", "strong", "em", "u", "s",
    "sub", "sup", "mark", "small", "code", "pre", "a", "table", "th", "td", "img",
    "hr", "figcaption",
})
ROLE_SLOTS = frozenset({ROLE_LEAD, ROLE_SYNC, ROLE_SCENE, ROLE_SIGNATURE})
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

TOKEN_GROUPS = (
    ("正文", ("body_size", "line_height", "paragraph_gap", "text_color")),
    ("配色与标题", ("accent_color", "title_align")),
)
TOKEN_ORDER = tuple(key for _title, keys in TOKEN_GROUPS for key in keys)
TOKEN_SPECS = {
    "body_size": {
        "label": "正文字号",
        "kind": "select",
        "options": tuple((value, value) for value in (
            "13px", "14px", "15px", "16px", "17px", "18px", "19px", "20px",
            "22px", "24px",
        )),
        "targets": (("container", "font-size"),),
    },
    "line_height": {
        "label": "行高",
        "kind": "select",
        "options": tuple((value, value) for value in (
            "1.4", "1.5", "1.6", "1.65", "1.7", "1.75", "1.8", "1.85",
            "1.9", "2", "2.1", "2.2",
        )),
        "targets": (
            ("container", "line-height"), ("lead", "line-height"),
            ("sync", "line-height"), ("scene", "line-height"),
        ),
    },
    "paragraph_gap": {
        "label": "段后间距",
        "kind": "select",
        "options": tuple((value, value) for value in (
            "0", "0.25em", "0.5em", "0.75em", "1em", "1.25em", "1.5em", "2em",
        )),
        "targets": (
            ("p", "margin-bottom"), ("quote_p", "margin-bottom"),
            ("lead", "margin-bottom"), ("sync", "margin-bottom"),
            ("scene", "margin-bottom"),
        ),
    },
    "text_color": {
        "label": "正文颜色",
        "kind": "color",
        "targets": (
            ("container", "color"), ("lead", "color"), ("sync", "color"),
            ("scene", "color"), ("blockquote", "color"),
        ),
    },
    "title_align": {
        "label": "主标题对齐",
        "kind": "select",
        "options": (("left", "左对齐"), ("center", "居中"), ("right", "右对齐")),
        "targets": (("title", "text-align"),),
    },
    "accent_color": {
        "label": "强调色",
        "kind": "color",
        "targets": (
            ("a", "color"), ("h2", "border-color"), ("sync", "border-color"),
            ("blockquote", "border-color"),
        ),
    },
}
TOKEN_BASE = {
    "body_size": ("container", "font-size"),
    "line_height": ("container", "line-height"),
    "paragraph_gap": ("p", "margin-bottom"),
    "text_color": ("container", "color"),
    "accent_color": ("a", "color"),
    "title_align": ("title", "text-align"),
}


def _token_base_value(base_slots: dict[str, str], key: str) -> str:
    slot, prop = TOKEN_BASE[key]
    declarations = {}
    for part in (base_slots.get(slot) or "").split(";"):
        if ":" not in part:
            continue
        name, value = part.split(":", 1)
        declarations[name.strip().lower()] = value.strip()
    if prop in declarations:
        return declarations[prop]
    if prop == "margin-bottom" and "margin" in declarations:
        parts = declarations["margin"].split()
        if len(parts) >= 3:
            return parts[2]
        if parts:
            return parts[0]
    return ""


def token_base_values(slug: str) -> dict[str, str]:
    """各全局 token 在内置预设中的基础值，供管理页显示“跟随预设”。"""
    base_slots = PRESETS[get_preset(slug)]
    return {key: _token_base_value(base_slots, key) for key in TOKEN_ORDER}


def validate_tokens(raw: dict | None) -> dict[str, str]:
    """校验全局主题 token；值必须是固定选项或六位十六进制颜色。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("全局风格参数格式不正确")
    unknown = [key for key in raw if key not in TOKEN_SPECS]
    if unknown:
        raise ValueError("未知全局风格参数：%s" % unknown[0])
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        text = str(value or "").strip()
        if not text:
            continue
        spec = TOKEN_SPECS[key]
        if spec["kind"] == "color":
            if not _HEX_COLOR.fullmatch(text):
                raise ValueError("%s需为 #RRGGBB 格式的颜色" % spec["label"])
        else:
            allowed = {item[0] for item in spec["options"]}
            if text not in allowed:
                raise ValueError("%s的值不在可选范围内" % spec["label"])
        cleaned[key] = text
    return cleaned


def _apply_token_slots(
    slots: dict[str, str], tokens: dict[str, str]
) -> dict[str, str]:
    updates: dict[str, list[tuple[str, str]]] = {}
    for key in TOKEN_ORDER:
        value = tokens.get(key)
        if not value:
            continue
        for slot, prop in TOKEN_SPECS[key]["targets"]:
            updates.setdefault(slot, []).append((prop, value))
    if not updates:
        return slots
    result = dict(slots)
    for slot, items in updates.items():
        declarations: list[tuple[str, str]] = []
        index: dict[str, int] = {}
        for part in (slots.get(slot) or "").split(";"):
            if ":" not in part:
                continue
            name, value = part.split(":", 1)
            name = name.strip().lower()
            value = value.strip()
            if not name or not value:
                continue
            if name in index:
                declarations[index[name]] = (name, value)
            else:
                index[name] = len(declarations)
                declarations.append((name, value))
        for prop, value in items:
            if prop in index:
                declarations[index[prop]] = (prop, value)
            else:
                index[prop] = len(declarations)
                declarations.append((prop, value))
        result[slot] = "".join("%s:%s;" % item for item in declarations)
    return result


def compile_theme(base: str, tokens: dict | None = None) -> dict[str, str]:
    """编译主题：基础预设角色样式 + 最多 6 项全局参数；不叠加任意 CSS。"""
    slug = get_preset(base)
    styles = {
        key: PRESETS[slug].get(key, "")
        for key in STYLE_KEYS
    }
    return _apply_token_slots(styles, validate_tokens(tokens))


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    children: list


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("", {}, [])
        self.stack = [self.root]
        self.skip_depth = 0

    def _node(self, tag: str, attrs) -> _Node:
        node = _Node(tag, {}, [])
        for raw_name, raw_value in attrs:
            name = (raw_name or "").lower()
            value = raw_value if raw_value is not None else ""
            if name.startswith("on"):
                continue
            node.attrs[name] = value
        return node

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in DROP_CONTENT_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        node = self._node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in DROP_CONTENT_TAGS or self.skip_depth:
            return
        self.stack[-1].children.append(self._node(tag, attrs))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in DROP_CONTENT_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth:
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                self.stack = self.stack[:index]
                return

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        children = self.stack[-1].children
        if children and isinstance(children[-1], str):
            children[-1] += data
        else:
            children.append(data)


def _parse(content: str) -> _Node:
    builder = _TreeBuilder()
    builder.feed(content or "")
    builder.close()
    return builder.root


def _attr_int(value: str, default: int = 1) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return parsed if 1 <= parsed <= 100 else default


def _safe_href(value: str) -> str:
    text = (value or "").strip()
    if not text or not SAFE_URL.match(text):
        return ""
    return text


def merge_inline_style(base: str, extra: str) -> str:
    """主题样式优先；源稿件的任意内联样式一律不覆盖主题。

    这样同一主题在不同稿件上输出稳定，也避免历史编辑器产生的局部颜色/
    字号污染整套主题。参数 ``extra`` 保留仅为兼容旧调用点，不参与合并。
    """
    return base or ""


class _Renderer:
    def __init__(
        self,
        preset: str = DEFAULT_PRESET,
        *,
        tokens: dict | None = None,
        strip_markers: bool = True,
        exclude_roles=None,
    ) -> None:
        self.slug = preset if preset in PRESETS else DEFAULT_PRESET
        self.slots = compile_theme(self.slug, tokens)
        self.preset = {**PRESETS[self.slug], **self.slots}
        self.strip_markers = strip_markers
        self.exclude_roles = frozenset(exclude_roles or ())
        self.image_count = 0
        self.table_count = 0
        self.link_count = 0
        self.marker_count = 0
        self.marker_stripped = 0

    # ------------------------------------------------------------------ 语义
    def text(self, nodes: list) -> str:
        parts: list[str] = []
        for node in nodes:
            if isinstance(node, str):
                parts.append(node)
            elif node.tag == "br":
                parts.append("\n")
            else:
                parts.append(self.text(node.children))
        return "".join(parts)

    def _drop_prefix(self, nodes: list, count: int) -> int:
        for index, node in enumerate(nodes):
            if count <= 0:
                break
            if isinstance(node, str):
                if count >= len(node):
                    count -= len(node)
                    nodes[index] = ""
                else:
                    nodes[index] = node[count:]
                    count = 0
            elif node.tag != "br":
                count = self._drop_prefix(node.children, count)
        return count

    def paragraph(
        self, nodes: list, *, quote: bool, out: list[str], extra_style: str = ""
    ) -> None:
        text = self.text(nodes)
        _kind, role, marker = semantic_rules.classify_text(text)
        if role in self.exclude_roles:
            return
        if marker:
            self.marker_count += 1
            if self.strip_markers:
                stripped = text.lstrip()
                if stripped.startswith(marker):
                    prefix = len(text) - len(stripped) + len(marker)
                    self._drop_prefix(nodes, prefix)
                    self.marker_stripped += 1
        style = self.preset["quote_p" if quote else "p"]
        if role in ROLE_SLOTS:
            style = self.slots.get(role) or style
        style = merge_inline_style(style, extra_style)
        out.append('<p style="%s">%s</p>' % (style, self.inline(nodes)))

    # ------------------------------------------------------------------ 块级
    def blocks(self, nodes: list, *, quote: bool = False) -> str:
        out: list[str] = []
        buffer: list = []

        def flush() -> None:
            if not buffer:
                return
            if self._visible(buffer):
                self.paragraph(buffer, quote=quote, out=out)
            buffer.clear()

        for node in nodes:
            if isinstance(node, str):
                buffer.append(node)
                continue
            tag = node.tag
            if tag in DROP_CONTENT_TAGS or not tag:
                continue
            if tag in ("div", "section", "article", "header", "footer", "aside", "main", "figure"):
                flush()
                out.append(self.blocks(node.children, quote=quote))
            elif tag == "p":
                flush()
                self.paragraph(
                    node.children, quote=quote, out=out,
                    extra_style=node.attrs.get("style", ""),
                )
            elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                flush()
                if tag in ("h1", "h2"):
                    style, wrapper = self.preset["h2"], "h2"
                elif tag in ("h3", "h4"):
                    style, wrapper = self.preset["h3"], "h3"
                else:
                    style, wrapper = self.preset["h4"], "h4"
                style = merge_inline_style(style, node.attrs.get("style", ""))
                out.append('<%s style="%s">%s</%s>' % (wrapper, style, self.inline(node.children), wrapper))
            elif tag == "blockquote":
                flush()
                style = merge_inline_style(self.preset["blockquote"], node.attrs.get("style", ""))
                out.append('<blockquote style="%s">%s</blockquote>' % (
                    style, self.blocks(node.children, quote=True)))
            elif tag in ("ul", "ol"):
                flush()
                out.append(self.list_block(node, ordered=(tag == "ol")))
            elif tag == "li":
                flush()
                out.append(self.list_item(node))
            elif tag == "pre":
                flush()
                style = merge_inline_style(self.preset["pre"], node.attrs.get("style", ""))
                out.append('<pre style="%s">%s</pre>' % (
                    style, html.escape(self.pre_text(node), quote=False)))
            elif tag == "hr":
                flush()
                out.append('<hr style="%s">' % merge_inline_style(
                    self.preset["hr"], node.attrs.get("style", "")))
            elif tag == "table":
                flush()
                out.append(self.table(node))
            elif tag == "figcaption":
                flush()
                style = merge_inline_style(self.preset["figcaption"], node.attrs.get("style", ""))
                out.append('<p style="%s">%s</p>' % (
                    style, self.inline(node.children)))
            elif tag == "dl":
                flush()
                out.append(self.blocks(node.children, quote=quote))
            elif tag == "dt":
                flush()
                style = merge_inline_style(self.preset["p"], node.attrs.get("style", ""))
                out.append('<p style="%s"><strong style="%s">%s</strong></p>' % (
                    style, self.preset["strong"], self.inline(node.children)))
            elif tag == "dd":
                flush()
                style = merge_inline_style(self.preset["p"], node.attrs.get("style", ""))
                out.append('<p style="%s">%s</p>' % (style, self.inline(node.children)))
            elif tag in ("thead", "tbody", "tfoot", "tr", "td", "th", "caption"):
                # 表格外的结构标签按容器降级，避免内容丢失
                flush()
                out.append(self.blocks(node.children, quote=quote))
            else:
                buffer.append(node)
        flush()
        return "".join(out)

    def _visible(self, nodes: list) -> bool:
        for node in nodes:
            if isinstance(node, str):
                if node.strip():
                    return True
            elif node.tag not in ("br",):
                return True
            elif node.tag == "img":
                return True
        return False

    # ------------------------------------------------------------------ 行内
    def inline(self, nodes: list) -> str:
        out: list[str] = []
        for node in nodes:
            if isinstance(node, str):
                out.append(html.escape(node, quote=False))
                continue
            tag = node.tag
            if tag == "br":
                out.append("<br>")
            elif tag == "img":
                self.image_count += 1
                alt = (node.attrs.get("alt") or "").strip() or "图片"
                out.append('<span style="%s">【图片：%s（请在公众号后台重新上传）】</span>' % (
                    self.preset["img"], html.escape(alt, quote=False)))
            elif tag in ("strong", "b"):
                style = merge_inline_style(self.preset["strong"], node.attrs.get("style", ""))
                out.append('<strong style="%s">%s</strong>' % (style, self.inline(node.children)))
            elif tag in ("em", "i"):
                style = merge_inline_style(self.preset["em"], node.attrs.get("style", ""))
                out.append('<em style="%s">%s</em>' % (style, self.inline(node.children)))
            elif tag == "u":
                style = merge_inline_style(self.preset["u"], node.attrs.get("style", ""))
                out.append('<u style="%s">%s</u>' % (style, self.inline(node.children)))
            elif tag in ("s", "del"):
                style = merge_inline_style(self.preset["s"], node.attrs.get("style", ""))
                out.append('<s style="%s">%s</s>' % (style, self.inline(node.children)))
            elif tag == "ins":
                style = merge_inline_style("text-decoration:underline;", node.attrs.get("style", ""))
                out.append('<span style="%s">%s</span>' % (style, self.inline(node.children)))
            elif tag in ("sub", "sup"):
                style = merge_inline_style(self.preset[tag], node.attrs.get("style", ""))
                out.append('<%s style="%s">%s</%s>' % (tag, style, self.inline(node.children), tag))
            elif tag == "mark":
                style = merge_inline_style(self.preset["mark"], node.attrs.get("style", ""))
                out.append('<mark style="%s">%s</mark>' % (style, self.inline(node.children)))
            elif tag == "small":
                style = merge_inline_style(self.preset["small"], node.attrs.get("style", ""))
                out.append('<small style="%s">%s</small>' % (style, self.inline(node.children)))
            elif tag == "code":
                style = merge_inline_style(self.preset["code"], node.attrs.get("style", ""))
                out.append('<code style="%s">%s</code>' % (style, self.inline(node.children)))
            elif tag == "a":
                href = _safe_href(node.attrs.get("href", ""))
                inner = self.inline(node.children)
                if href:
                    self.link_count += 1
                    style = merge_inline_style(self.preset["a"], node.attrs.get("style", ""))
                    out.append('<a style="%s" href="%s" target="_blank" rel="noopener noreferrer">%s</a>' % (
                        style, html.escape(href, quote=True), inner))
                else:
                    out.append(inner)
            elif tag == "span":
                style = merge_inline_style("", node.attrs.get("style", ""))
                inner = self.inline(node.children)
                if style:
                    out.append('<span style="%s">%s</span>' % (style, inner))
                else:
                    out.append(inner)
            else:
                # 未知标签：只保留内容（属性全部丢弃）
                out.append(self.inline(node.children))
        return "".join(out)

    # ------------------------------------------------------------------ 列表
    def list_block(self, node: _Node, *, ordered: bool) -> str:
        wrapper = "ol" if ordered else "ul"
        style = merge_inline_style(self.preset[wrapper], node.attrs.get("style", ""))
        items: list[str] = []
        for child in node.children:
            if isinstance(child, str):
                if child.strip():
                    items.append(self._li([child]))
                continue
            if child.tag == "li":
                items.append(self.list_item(child))
            elif child.tag in ("ul", "ol"):
                items.append(self.list_block(child, ordered=(child.tag == "ol")))
            else:
                items.append(self.list_item(_Node("li", {}, [child])))
        return '<%s style="%s">%s</%s>' % (wrapper, style, "".join(items), wrapper)

    def list_item(self, node: _Node) -> str:
        parts: list[str] = []
        buffer: list = []

        def flush() -> None:
            if buffer:
                rendered = self.inline(buffer)
                if rendered.strip():
                    parts.append(rendered)
                buffer.clear()

        for child in node.children:
            if isinstance(child, str):
                buffer.append(child)
                continue
            if child.tag in ("ul", "ol"):
                flush()
                parts.append(self.list_block(child, ordered=(child.tag == "ol")))
            elif child.tag in ("p", "div", "section", "article"):
                flush()
                rendered = self.inline(child.children)
                if rendered.strip():
                    parts.append(rendered)
            else:
                buffer.append(child)
        flush()
        style = merge_inline_style(self.preset["li"], node.attrs.get("style", ""))
        return '<li style="%s">%s</li>' % (style, "<br>".join(parts) if parts else "<br>")

    def _li(self, nodes: list) -> str:
        inner = self.inline(nodes)
        return '<li style="%s">%s</li>' % (self.preset["li"], inner if inner.strip() else "<br>")

    # ------------------------------------------------------------------ 其他
    def pre_text(self, node: _Node) -> str:
        parts: list[str] = []
        for child in node.children:
            if isinstance(child, str):
                parts.append(child)
            elif child.tag == "br":
                parts.append("\n")
            else:
                parts.append(self.pre_text(child))
        return "".join(parts)

    def table(self, node: _Node) -> str:
        self.table_count += 1
        rows: list[str] = []
        captions: list[str] = []

        def collect_rows(parent: _Node) -> None:
            for child in parent.children:
                if isinstance(child, str):
                    continue
                if child.tag == "caption":
                    style = merge_inline_style(self.preset["figcaption"], child.attrs.get("style", ""))
                    captions.append('<p style="%s">%s</p>' % (
                        style, self.inline(child.children)))
                elif child.tag == "tr":
                    rows.append(self._row(child))
                elif child.tag in ("thead", "tbody", "tfoot"):
                    collect_rows(child)

        collect_rows(node)
        style = merge_inline_style(self.preset["table"], node.attrs.get("style", ""))
        body = '<table style="%s"><tbody>%s</tbody></table>' % (style, "".join(rows))
        return "".join(captions) + body

    def _row(self, tr: _Node) -> str:
        cells: list[str] = []
        for child in tr.children:
            if isinstance(child, str) or child.tag not in ("td", "th"):
                continue
            tag = child.tag
            attrs = ""
            for name in ("colspan", "rowspan"):
                raw = child.attrs.get(name)
                if raw is not None:
                    attrs += ' %s="%d"' % (name, _attr_int(raw))
            inner = self.inline(child.children)
            if not inner.strip():
                inner = "&nbsp;"
            style = merge_inline_style(self.preset[tag], child.attrs.get("style", ""))
            cells.append('<%s style="%s"%s>%s</%s>' % (tag, style, attrs, inner, tag))
        return "<tr>%s</tr>" % "".join(cells)


def get_preset(slug: str) -> str:
    return slug if slug in PRESETS else DEFAULT_PRESET


_SIGNATURE_P = re.compile(r'<p style="([^"]*)">(.*?)</p>', re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


def _apply_signature_style(body: str, slots: dict[str, str]) -> str:
    """末尾一至两个正文段落命中署名规则时套用署名样式。"""
    style = slots.get(ROLE_SIGNATURE)
    if not style:
        return body
    matches = list(_SIGNATURE_P.finditer(body))
    for match in reversed(matches[-2:]):
        text = html.unescape(_TAG_RE.sub("", match.group(2))).strip()
        if not text:
            continue
        if semantic_rules.classify_text(text)[1] != ROLE_BODY:
            continue
        if semantic_rules.is_signature(text):
            merged = merge_inline_style(style, match.group(1))
            replacement = '<p style="%s">%s</p>' % (merged, match.group(2))
            return body[: match.start()] + replacement + body[match.end():]
    return body


def render_article(
    title: str,
    content: str,
    preset: str = DEFAULT_PRESET,
    *,
    tokens: dict | None = None,
    strip_markers: bool = True,
    exclude_roles=None,
    label: str | None = None,
) -> dict:
    """渲染正文（不含稿件标题），返回可安全嵌入页面的 HTML 与统计信息。"""
    slug = get_preset(preset)
    renderer = _Renderer(
        slug, tokens=tokens, strip_markers=strip_markers,
        exclude_roles=exclude_roles,
    )
    content = semantic_rules.strip_leading_title_html(content or "", title or "")
    body = renderer.blocks(_parse(content).children)
    body = _apply_signature_style(body, renderer.slots)
    wrapped = '<section style="%s">%s</section>' % (renderer.slots["container"], body)
    return {
        "html": wrapped,
        "title": title or "",
        "preset": slug,
        "preset_label": label or PRESETS[slug]["label"],
        "image_count": renderer.image_count,
        "table_count": renderer.table_count,
        "link_count": renderer.link_count,
        "marker_count": renderer.marker_count,
        "marker_stripped": renderer.marker_stripped,
        "strip_markers": bool(strip_markers),
        "empty": not body.strip(),
    }


def render_preview(
    title: str,
    content: str,
    preset: str = DEFAULT_PRESET,
    *,
    tokens: dict | None = None,
    strip_markers: bool = True,
    exclude_roles=None,
    label: str | None = None,
) -> dict:
    """渲染含标题的整篇预览；主题页与扩展 API 共用同一路径。"""
    render = render_article(
        title, content, preset, tokens=tokens,
        strip_markers=strip_markers, exclude_roles=exclude_roles, label=label,
    )
    styles = compile_theme(render["preset"], tokens)
    safe_title = html.escape(title or "", quote=False)
    heading = (
        '<h1 style="%s">%s</h1>' % (styles["title"], safe_title)
        if (title or "").strip() else ""
    )
    body_html = render["html"]
    return {
        **render,
        "html": heading + body_html,
        "title_html": heading,
        "body_html": body_html,
    }
