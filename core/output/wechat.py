"""内容编发渲染（当前面向公众号编辑器）：把稿件正文 HTML 转成内联样式 HTML。

约束：
- 纯本地、零依赖，不访问网络；只用标准库解析与重建 HTML。
- 不信任输入属性：只输出固定白名单标签、固定预设样式与经过校验的链接。
- 图片无法在内网环境下被编辑器抓取，统一渲染为占位提示，需人工在编辑器后台重传。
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

INFO_SPEAKER = "speaker"
INFO_CONTENT = "content"
INFO_MODES = (INFO_SPEAKER, INFO_CONTENT)

PRESETS: dict[str, dict[str, str]] = {
    "standard": {
        "label": "标准通讯",
        "description": "首行缩进 2 字、两端对齐与密排，适合消息、通讯与日常报道。",
        "basis": "GB/T 9704—2012 段落规范 · W3C《中文排版需求》",
        "summary": "正文 16px · 行高 1.75 · 首行缩进 2 字符 · 两端对齐",
        "container": "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;font-size:16px;line-height:1.75;color:#222222;letter-spacing:0;word-break:break-word;",
        "title": "margin:0 0 24px;font-size:24px;line-height:1.45;font-weight:700;color:#1a1a1a;text-align:center;",
        "p": "margin:0 0 0.25em;text-align:justify;text-indent:2em;",
        "quote_p": "margin:0 0 0.25em;text-align:justify;text-indent:2em;",
        "lead": "margin:0 0 0.25em;font-size:17px;line-height:1.75;color:#1a1a1a;font-weight:600;text-align:justify;text-indent:2em;",
        "sync": "margin:0.8em 0;padding:10px 14px;background-color:#f4f6f9;border-left:3px solid #9bb7d4;font-size:15px;line-height:1.7;color:#333333;text-indent:2em;",
        "scene": "margin:0.5em 0;font-size:15px;line-height:1.7;color:#555555;text-align:justify;text-indent:2em;",
        "signature": "margin:1.2em 0 0;font-size:13px;line-height:1.6;color:#6b7280;text-align:right;",
        "h2": "margin:1.6em 0 0.7em;font-size:20px;line-height:1.45;font-weight:700;color:#1a1a1a;",
        "h3": "margin:1.4em 0 0.6em;font-size:18px;line-height:1.45;font-weight:700;color:#1a1a1a;",
        "h4": "margin:1.2em 0 0.5em;font-size:16px;line-height:1.5;font-weight:700;color:#222222;",
        "blockquote": "margin:1em 0;padding:10px 14px;background:#f6f7f9;border-left:3px solid #b8c4d4;color:#333333;",
        "ul": "margin:0 0 0.5em;padding-left:1.75em;",
        "ol": "margin:0 0 0.5em;padding-left:1.75em;",
        "li": "margin:0.25em 0;",
        "strong": "font-weight:700;color:#1a1a1a;",
        "em": "font-style:normal;font-weight:600;",
        "u": "text-decoration:underline;",
        "s": "text-decoration:line-through;",
        "sub": "font-size:78%;vertical-align:sub;",
        "sup": "font-size:78%;vertical-align:super;",
        "mark": "background:#fff3b0;color:#222222;",
        "small": "font-size:13px;color:#6b7280;",
        "code": "padding:1px 4px;background:#f3f4f6;border-radius:3px;font-size:90%;font-family:Menlo,Consolas,monospace;",
        "pre": "margin:1em 0;padding:12px;background:#f6f8fa;border-radius:4px;overflow-x:auto;font-size:88%;line-height:1.6;white-space:pre-wrap;",
        "a": "color:#1d5caf;text-decoration:underline;",
        "table": "width:100%;border-collapse:collapse;margin:1em 0;font-size:14px;",
        "th": "border:1px solid #d4dce5;padding:6px 8px;background:#f2f5f8;font-weight:700;text-align:left;vertical-align:top;",
        "td": "border:1px solid #d4dce5;padding:6px 8px;text-align:left;vertical-align:top;",
        "img": "display:inline-block;margin:0.2em 0;padding:8px 10px;border:1px dashed #b8c7dc;background:#f7faff;color:#6b7c93;font-size:14px;line-height:1.5;",
        "hr": "border:0;border-top:1px solid #d9dee5;margin:1.6em 0;",
        "figcaption": "margin:0.4em 0 1em;font-size:13px;line-height:1.5;color:#6b7280;text-align:center;",
    },
    "magazine": {
        "label": "深度专栏",
        "description": "宋体正文、舒展行距与居中标题，适合人物、专栏与深度稿。",
        "basis": "W3C《中文排版需求》段落原则 · 中文杂志版式惯例",
        "summary": "正文 17px · 行高 1.9 · 首行缩进 2 字符 · 宋体",
        "container": "font-family:'Songti SC','SimSun',serif;font-size:17px;line-height:1.9;color:#2c3e50;letter-spacing:0;word-break:break-word;",
        "title": "margin:0 0 28px;font-size:25px;line-height:1.45;font-weight:700;color:#1f2d3d;text-align:center;",
        "p": "margin:0 0 0.5em;text-align:justify;text-indent:2em;",
        "quote_p": "margin:0 0 0.5em;text-align:justify;text-indent:2em;",
        "lead": "margin:0 0 0.5em;font-size:18px;line-height:1.85;color:#1f2d3d;font-weight:600;text-align:justify;text-indent:2em;",
        "sync": "margin:1em 0;padding:10px 14px;background-color:#faf7f2;border-left:3px solid #c8a165;font-size:15px;line-height:1.75;color:#444444;text-indent:2em;",
        "scene": "margin:0.8em 0;font-size:15px;line-height:1.8;color:#4b4b4b;text-align:justify;text-indent:2em;",
        "signature": "margin:1.2em 0 0;font-size:13px;line-height:1.6;color:#6b7280;text-align:right;",
        "h2": "margin:1.8em 0 0.9em;padding:0 0 6px;border-bottom:1px solid #d8c3a5;font-size:22px;line-height:1.45;font-weight:700;color:#1f2d3d;text-align:center;",
        "h3": "margin:1.5em 0 0.7em;font-size:18px;line-height:1.45;font-weight:700;color:#1f2d3d;",
        "h4": "margin:1.3em 0 0.5em;font-size:16px;line-height:1.5;font-weight:700;color:#2f3b4a;",
        "blockquote": "margin:1.2em 0;padding:12px 18px;background:#faf7f2;border-left:3px solid #c8a165;color:#444444;",
        "ul": "margin:0 0 0.75em;padding-left:1.6em;",
        "ol": "margin:0 0 0.75em;padding-left:1.6em;",
        "li": "margin:0.3em 0;",
        "strong": "font-weight:700;color:#1f2d3d;",
        "em": "font-style:normal;font-weight:600;",
        "u": "text-decoration:underline;",
        "s": "text-decoration:line-through;",
        "sub": "font-size:78%;vertical-align:sub;",
        "sup": "font-size:78%;vertical-align:super;",
        "mark": "background:#fff3b0;color:#222222;",
        "small": "font-size:13px;color:#6b7280;",
        "code": "padding:1px 4px;background:#f3f4f6;border-radius:3px;font-size:90%;font-family:Menlo,Consolas,monospace;",
        "pre": "margin:1em 0;padding:12px;background:#f6f8fa;border-radius:4px;overflow-x:auto;font-size:88%;line-height:1.6;white-space:pre-wrap;",
        "a": "color:#8a6d3b;text-decoration:underline;",
        "table": "width:100%;border-collapse:collapse;margin:1em 0;font-size:14px;",
        "th": "border:1px solid #d9cbb4;padding:6px 8px;background:#faf7f2;font-weight:700;text-align:left;vertical-align:top;",
        "td": "border:1px solid #d9cbb4;padding:6px 8px;text-align:left;vertical-align:top;",
        "img": "display:inline-block;margin:0.2em 0;padding:8px 10px;border:1px dashed #d9cbb4;background:#faf7f2;color:#7a6a52;font-size:14px;line-height:1.5;",
        "hr": "border:0;border-top:1px solid #e4dccd;margin:1.8em 0;",
        "figcaption": "margin:0.4em 0 1em;font-size:13px;line-height:1.5;color:#6b7280;text-align:center;",
    },
    "brief": {
        "label": "政务简报",
        "description": "仿宋正文、规范缩进与克制配色，适合通知、简报与政务资讯。",
        "basis": "GB/T 9704—2012《党政机关公文格式》版式原则",
        "summary": "正文 16px · 行高 1.75 · 首行缩进 2 字符 · 仿宋",
        "container": "font-family:'FangSong','FangSong_GB2312','STFangsong','Songti SC',serif;font-size:16px;line-height:1.75;color:#1a1a1a;letter-spacing:0;word-break:break-word;",
        "title": "margin:0 0 24px;font-size:24px;line-height:1.45;font-weight:700;color:#1a1a1a;text-align:center;",
        "p": "margin:0;text-align:justify;text-indent:2em;",
        "quote_p": "margin:0;text-align:justify;text-indent:2em;",
        "lead": "margin:0;font-size:16px;line-height:1.75;color:#1a1a1a;font-weight:600;text-align:justify;text-indent:2em;",
        "sync": "margin:0.8em 0;padding:8px 12px;background-color:#f5f7fa;border-left:3px solid #7f95ad;font-size:15px;line-height:1.7;color:#333333;text-indent:2em;",
        "scene": "margin:0.4em 0;font-size:15px;line-height:1.7;color:#555555;text-align:justify;text-indent:2em;",
        "signature": "margin:1.2em 0 0;font-size:13px;line-height:1.6;color:#555555;text-align:right;",
        "h2": "margin:1.4em 0 0.6em;font-size:20px;line-height:1.45;font-weight:700;color:#1a1a1a;",
        "h3": "margin:1.2em 0 0.5em;font-size:18px;line-height:1.45;font-weight:700;color:#1a1a1a;",
        "h4": "margin:1em 0 0.4em;font-size:16px;line-height:1.5;font-weight:700;color:#1a1a1a;",
        "blockquote": "margin:0.9em 0;padding:9px 12px;background:#f5f7fa;border-left:3px solid #9bb7d4;color:#333333;",
        "ul": "margin:0 0 0.5em;padding-left:1.75em;",
        "ol": "margin:0 0 0.5em;padding-left:1.75em;",
        "li": "margin:0.25em 0;",
        "strong": "font-weight:700;color:#1a1a1a;",
        "em": "font-style:normal;font-weight:600;",
        "u": "text-decoration:underline;",
        "s": "text-decoration:line-through;",
        "sub": "font-size:78%;vertical-align:sub;",
        "sup": "font-size:78%;vertical-align:super;",
        "mark": "background:#fff3b0;color:#222222;",
        "small": "font-size:13px;color:#555555;",
        "code": "padding:1px 4px;background:#f3f4f6;border-radius:3px;font-size:90%;font-family:Menlo,Consolas,monospace;",
        "pre": "margin:0.9em 0;padding:10px;background:#f6f8fa;border-radius:4px;overflow-x:auto;font-size:88%;line-height:1.55;white-space:pre-wrap;",
        "a": "color:#1d5caf;text-decoration:underline;",
        "table": "width:100%;border-collapse:collapse;margin:0.9em 0;font-size:14px;",
        "th": "border:1px solid #cfd8e3;padding:5px 7px;background:#f2f6fb;font-weight:700;text-align:left;vertical-align:top;",
        "td": "border:1px solid #cfd8e3;padding:5px 7px;text-align:left;vertical-align:top;",
        "img": "display:inline-block;margin:0.2em 0;padding:7px 9px;border:1px dashed #b8c7dc;background:#f7faff;color:#6b7c93;font-size:13px;line-height:1.5;",
        "hr": "border:0;border-top:1px solid #dcdfe6;margin:1.4em 0;",
        "figcaption": "margin:0.4em 0 0.9em;font-size:12px;line-height:1.5;color:#6b7280;text-align:center;",
    },
}

SAFE_URL = re.compile(r"^\s*(?:https?:|mailto:|tel:|/(?!/)|#)", re.IGNORECASE)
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

# 组件化方案：由预置/自定义主题配置启用的块级外观，全部为白名单枚举，不接受任意 CSS。
COMPONENT_DEFAULTS: dict[str, object] = {
    "lead": "plain",
    "quote": "bar",
    "heading": "plain",
    "highlight": "background",
    "divider": "line",
    "image": "inline",
    "table": {"variant": "bordered", "wrap": 0},
    "signature": "plain",
}
COMPONENT_SPECS: dict[str, dict] = {
    "lead": {
        "label": "导语",
        "kind": "enum",
        "options": (("plain", "普通加粗"), ("bar", "左侧色条"), ("card", "卡片框")),
    },
    "quote": {
        "label": "引用块",
        "kind": "enum",
        "options": (("plain", "无边框"), ("bar", "左侧色条"), ("card", "卡片框")),
    },
    "heading": {
        "label": "小标题",
        "kind": "enum",
        "options": (
            ("plain", "普通"), ("bar", "左侧色条"),
            ("underline", "下划线"), ("number", "自动序号"),
        ),
    },
    "highlight": {
        "label": "标记块默认",
        "kind": "enum",
        "options": (("background", "沿用浅底色"), ("accent", "强调色底"), ("radius", "圆角")),
    },
    "divider": {
        "label": "分隔线",
        "kind": "enum",
        "options": (("line", "细横线"), ("short", "居中短线"), ("dashed", "虚线")),
    },
    "image": {
        "label": "图片占位",
        "kind": "enum",
        "options": (("inline", "行内占位"), ("block", "整块居中")),
    },
    "table": {
        "label": "表格",
        "kind": "table",
        "variants": (("bordered", "有边框"), ("plain", "无边框")),
    },
    "signature": {
        "label": "文末署名",
        "kind": "enum",
        "options": (("plain", "普通"), ("bar", "左侧色条"), ("card", "卡片框")),
    },
}
COMPONENT_ORDER = (
    "lead", "quote", "heading", "highlight", "divider", "image", "table", "signature",
)
_COMPONENT_WRAP_VALUES = (0, 1)
_SAFE_STYLE_BLOCKLIST = ("<", ">", "url(", "expression(", "javascript:", "@import")


def default_components() -> dict:
    """当前默认组件配置（新库预置与无配置回退共用）。"""
    return {
        "lead": "plain", "quote": "bar", "heading": "plain",
        "highlight": "background", "divider": "line", "image": "inline",
        "table": {"variant": "bordered", "wrap": 0}, "signature": "plain",
    }


def validate_styles(raw: dict | None) -> dict[str, str]:
    """校验基础槽位样式（仅预置/迁移维护），禁止注入标签或外部资源。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("主题基础样式格式不正确")
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        if key not in STYLE_KEYS:
            raise ValueError("未知样式槽位：%s" % key)
        text = str(value or "").strip()
        if not text:
            continue
        lowered = text.lower()
        if any(token in lowered for token in _SAFE_STYLE_BLOCKLIST):
            raise ValueError("样式槽位 %s 含不安全内容" % key)
        cleaned[key] = text
    return cleaned


def validate_components(raw: dict | None) -> dict:
    """校验组件配置并按白名单枚举补全默认值。"""
    if raw is None:
        return default_components()
    if not isinstance(raw, dict):
        raise ValueError("组件配置格式不正确")
    unknown = [key for key in raw if key not in COMPONENT_SPECS]
    if unknown:
        raise ValueError("未知组件：%s" % unknown[0])
    result = default_components()
    for key in COMPONENT_ORDER:
        if key not in raw:
            continue
        value = raw[key]
        spec = COMPONENT_SPECS[key]
        if spec["kind"] == "table":
            if not isinstance(value, dict):
                raise ValueError("表格组件配置格式不正确")
            extra = [name for name in value if name not in ("variant", "wrap")]
            if extra:
                raise ValueError("表格组件含未知字段：%s" % extra[0])
            variant = str(value.get("variant") or "bordered").strip()
            allowed_variants = {item[0] for item in spec["variants"]}
            if variant not in allowed_variants:
                raise ValueError("表格边框样式不在可选范围内")
            wrap_raw = value.get("wrap", 0)
            if isinstance(wrap_raw, bool):
                wrap_raw = int(wrap_raw)
            elif wrap_raw not in _COMPONENT_WRAP_VALUES:
                if str(wrap_raw).strip() in ("0", "1"):
                    wrap_raw = int(str(wrap_raw).strip())
                else:
                    raise ValueError("表格滚动容器只能为 0 或 1")
            result[key] = {"variant": variant, "wrap": int(wrap_raw)}
            continue
        text = str(value or "").strip()
        allowed = {item[0] for item in spec["options"]}
        if text not in allowed:
            raise ValueError("%s组件取值不在可选范围内" % spec["label"])
        result[key] = text
    return result


DECORATION_SPECS: dict[str, dict] = {
    "title": {
        "label": "标题装饰",
        "assets": (
            ("none", "无"), ("rule", "顶部细线"),
            ("tag", "角标标签"), ("rule_tag", "细线 + 角标"),
        ),
        "label_max": 8,
        "default_label": "专题",
    },
    "divider": {
        "label": "分隔线装饰",
        "assets": (
            ("none", "默认横线"), ("dots", "圆点分隔"),
            ("diamond", "菱形分隔"), ("short", "居中短横线"),
        ),
        "label_max": 0,
        "default_label": "",
    },
    "signature": {
        "label": "署名装饰",
        "assets": (("none", "无"), ("stamp", "方形印章")),
        "label_max": 4,
        "default_label": "完",
    },
}
DECORATION_ORDER = ("title", "divider", "signature")

BLOCK_DECORATION_ORDER = (
    "body", "lead", "sync", "scene", "blockquote", "li", "h2", "h3", "h4",
)
BLOCK_DECORATION_SPECS: dict[str, dict] = {
    "body": {"label": "正文段落", "default_label": "要点"},
    "lead": {"label": "导语段落", "default_label": "导语"},
    "sync": {"label": "同期声段落", "default_label": "同期声"},
    "scene": {"label": "现场声段落", "default_label": "现场"},
    "blockquote": {"label": "引用块", "default_label": "引用"},
    "li": {"label": "列表项", "default_label": "要点"},
    "h2": {"label": "二级标题", "default_label": "小节"},
    "h3": {"label": "三级标题", "default_label": "小节"},
    "h4": {"label": "四级标题", "default_label": "要点"},
}
BLOCK_DECORATION_ASSETS = (
    ("none", "无"),
    ("left-bar", "左侧色条"),
    ("top-line", "顶部强调线"),
    ("bottom-line", "底部强调线"),
    ("dashed-box", "虚线框"),
    ("card", "浅底卡片"),
    ("label", "角标前缀"),
)
BLOCK_LABEL_MAX = 6


def default_decorations() -> dict:
    """装饰槽默认配置（全部关闭）。"""
    result = {
        slot: {"asset": "none", "label": "", "color": ""}
        for slot in DECORATION_ORDER
    }
    result["blocks"] = {
        slot: {"asset": "none", "label": "", "color": "", "background": ""}
        for slot in BLOCK_DECORATION_ORDER
    }
    result["markers"] = {}
    return result


def _clean_block_decoration(value, label_name: str, default_label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError("%s配置格式不正确" % label_name)
    extra = [
        name for name in value
        if name not in ("asset", "label", "color", "background")
    ]
    if extra:
        raise ValueError("%s含未知字段：%s" % (label_name, extra[0]))
    allowed_assets = {item[0] for item in BLOCK_DECORATION_ASSETS}
    asset = str(value.get("asset") or "none").strip()
    if asset not in allowed_assets:
        raise ValueError("%s素材不在可选范围内" % label_name)
    label = str(value.get("label") or "").strip()
    if label and asset != "label":
        raise ValueError("%s文字仅支持角标前缀" % label_name)
    if asset == "label" and not label:
        label = default_label
    if len(label) > BLOCK_LABEL_MAX:
        raise ValueError("%s文字不能超过 %d 字" % (label_name, BLOCK_LABEL_MAX))
    color = str(value.get("color") or "").strip().upper()
    if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("%s颜色需为 #RRGGBB" % label_name)
    background = str(value.get("background") or "").strip().upper()
    if background and not re.fullmatch(r"#[0-9a-fA-F]{6}", background):
        raise ValueError("%s底色需为 #RRGGBB" % label_name)
    return {
        "asset": asset, "label": label,
        "color": color, "background": background,
    }


def _tint_hex(color: str, ratio: float = 0.9) -> str:
    """把 #RRGGBB 与白色按比例混合，作为卡片/浅底的自动底色。"""
    raw = color.lstrip("#")
    if len(raw) != 6:
        return "#f4f6f9"
    try:
        channels = [int(raw[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return "#f4f6f9"
    mixed = [round(channel + (255 - channel) * ratio) for channel in channels]
    return "#%02x%02x%02x" % tuple(max(0, min(255, value)) for value in mixed)


def validate_decorations(raw: dict | None) -> dict:
    """校验装饰槽配置：只允许白名单素材、短文字与 #RRGGBB 颜色。"""
    if raw is None:
        return default_decorations()
    if not isinstance(raw, dict):
        raise ValueError("装饰配置格式不正确")
    allowed_top = set(DECORATION_SPECS) | {"blocks", "markers"}
    unknown = [key for key in raw if key not in allowed_top]
    if unknown:
        raise ValueError("未知装饰槽：%s" % unknown[0])
    result = default_decorations()
    for slot in DECORATION_ORDER:
        if slot not in raw:
            continue
        spec = DECORATION_SPECS[slot]
        value = raw[slot]
        if not isinstance(value, dict):
            raise ValueError("%s配置格式不正确" % spec["label"])
        extra = [name for name in value if name not in ("asset", "label", "color")]
        if extra:
            raise ValueError("%s含未知字段：%s" % (spec["label"], extra[0]))
        asset = str(value.get("asset") or "none").strip()
        allowed = {item[0] for item in spec["assets"]}
        if asset not in allowed:
            raise ValueError("%s选项不在可选范围内" % spec["label"])
        label = str(value.get("label") or "").strip()
        if label:
            if not spec["label_max"]:
                raise ValueError("%s不支持文字标签" % spec["label"])
            if len(label) > spec["label_max"]:
                raise ValueError(
                    "%s文字不能超过 %d 字" % (spec["label"], spec["label_max"])
                )
        color = str(value.get("color") or "").strip().upper()
        if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("%s颜色需为 #RRGGBB" % spec["label"])
        result[slot] = {"asset": asset, "label": label, "color": color}

    if "blocks" in raw:
        blocks = raw.get("blocks")
        if not isinstance(blocks, dict):
            raise ValueError("段落装饰配置格式不正确")
        unknown_blocks = [key for key in blocks if key not in BLOCK_DECORATION_SPECS]
        if unknown_blocks:
            raise ValueError("未知段落装饰槽：%s" % unknown_blocks[0])
        for slot in BLOCK_DECORATION_ORDER:
            if slot not in blocks:
                continue
            spec = BLOCK_DECORATION_SPECS[slot]
            result["blocks"][slot] = _clean_block_decoration(
                blocks[slot], spec["label"], spec["default_label"]
            )

    if "markers" in raw:
        markers = raw.get("markers")
        if not isinstance(markers, dict):
            raise ValueError("标记装饰配置格式不正确")
        for key, value in markers.items():
            keyword = str(key or "").strip()
            if not _MARKER_KEYWORD_RE.fullmatch(keyword):
                raise ValueError("标记装饰关键词格式不正确：%s" % keyword)
            result["markers"][keyword] = _clean_block_decoration(
                value, "%s 的标记" % keyword, "标记"
            )
    return result


def resolve_components(raw: dict | None = None, fallback: dict | None = None) -> dict:
    """合并基础组件与当前覆盖后校验；无配置时回退默认组件。"""
    merged = default_components()
    if fallback:
        try:
            merged = validate_components(fallback)
        except ValueError:
            pass
    if raw:
        if not isinstance(raw, dict):
            raise ValueError("组件配置格式不正确")
        base = dict(merged)
        for key, value in raw.items():
            if key == "table" and isinstance(value, dict):
                table = dict(base.get("table") or {"variant": "bordered", "wrap": 0})
                table.update(value)
                base[key] = table
            else:
                base[key] = value
        return validate_components(base)
    return merged

_SIZE_VALUES = (
    "13px", "14px", "15px", "16px", "17px", "18px", "19px", "20px",
    "22px", "24px",
)
_SIZE_OPTIONS = tuple((value, value) for value in _SIZE_VALUES)
_LINE_HEIGHT_VALUES = (
    "1.4", "1.5", "1.6", "1.65", "1.7", "1.75", "1.8", "1.85",
    "1.9", "2", "2.1", "2.2",
)
_LINE_HEIGHT_OPTIONS = tuple((value, value) for value in _LINE_HEIGHT_VALUES)
_ALIGN_OPTIONS = (
    ("left", "左对齐"), ("center", "居中"),
    ("right", "右对齐"), ("justify", "两端对齐"),
)

FONT_FAMILY_STACKS = {
    "system": "-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif",
    "sans": "'Helvetica Neue',Arial,'Microsoft YaHei','PingFang SC',sans-serif",
    "song": "'Songti SC','SimSun',serif",
    "kai": "'Kaiti SC','KaiTi',serif",
    "fangsong": "'FangSong','FangSong_GB2312','STFangsong','Songti SC',serif",
}

TOKEN_GROUPS = (
    ("正文", (
        "font_family", "body_size", "line_height", "letter_spacing",
        "paragraph_indent", "paragraph_gap", "text_color", "body_align",
    )),
    ("标题、强调与配色", (
        "title_color", "title_align", "strong_weight", "accent_color", "subtle_bg",
    )),
)
TOKEN_ORDER = tuple(key for _title, keys in TOKEN_GROUPS for key in keys)
TOKEN_SPECS = {
    "font_family": {
        "label": "正文字体",
        "kind": "select",
        "options": (
            ("system", "系统默认"), ("sans", "黑体"),
            ("song", "宋体"), ("kai", "楷体"), ("fangsong", "仿宋"),
        ),
        "targets": (("container", "font-family"),),
    },
    "body_size": {
        "label": "正文字号",
        "kind": "select",
        "options": _SIZE_OPTIONS,
        "targets": (
            ("container", "font-size"), ("p", "font-size"),
            ("quote_p", "font-size"), ("lead", "font-size"),
            ("sync", "font-size"), ("scene", "font-size"),
            ("h2", "font-size"), ("h3", "font-size"),
            ("h4", "font-size"), ("li", "font-size"),
        ),
    },
    "line_height": {
        "label": "行高",
        "kind": "select",
        "options": _LINE_HEIGHT_OPTIONS,
        "targets": (
            ("container", "line-height"), ("title", "line-height"),
            ("p", "line-height"), ("quote_p", "line-height"),
            ("lead", "line-height"), ("sync", "line-height"),
            ("scene", "line-height"), ("signature", "line-height"),
            ("h2", "line-height"), ("h3", "line-height"),
            ("h4", "line-height"), ("li", "line-height"),
            ("figcaption", "line-height"),
        ),
    },
    "letter_spacing": {
        "label": "字距",
        "kind": "select",
        "options": tuple((value, value) for value in (
            "0", "0.3px", "0.5px", "0.6px", "1px", "1.5px", "2px",
        )),
        "targets": (("container", "letter-spacing"),),
    },
    "paragraph_indent": {
        "label": "首行缩进",
        "kind": "select",
        "options": (
            ("0", "无缩进"), ("1em", "缩进 1 字符"), ("2em", "缩进 2 字符"),
        ),
        "targets": (
            ("p", "text-indent"), ("quote_p", "text-indent"),
            ("lead", "text-indent"), ("sync", "text-indent"),
            ("scene", "text-indent"),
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
            ("container", "color"), ("p", "color"),
            ("quote_p", "color"), ("lead", "color"),
            ("sync", "color"), ("scene", "color"),
            ("h2", "color"), ("h3", "color"), ("h4", "color"),
            ("blockquote", "color"), ("strong", "color"), ("li", "color"),
        ),
    },
    "body_align": {
        "label": "正文对齐",
        "kind": "select",
        "options": _ALIGN_OPTIONS,
        "targets": (
            ("p", "text-align"), ("quote_p", "text-align"),
            ("lead", "text-align"), ("sync", "text-align"),
            ("scene", "text-align"),
        ),
    },
    "title_color": {
        "label": "主标题颜色",
        "kind": "color",
        "targets": (("title", "color"),),
    },
    "title_align": {
        "label": "主标题对齐",
        "kind": "select",
        "options": (("left", "左对齐"), ("center", "居中"), ("right", "右对齐")),
        "targets": (("title", "text-align"),),
    },
    "strong_weight": {
        "label": "加粗字重",
        "kind": "select",
        "options": (("600", "半粗"), ("700", "加粗"), ("800", "特粗")),
        "targets": (("strong", "font-weight"),),
    },
    "accent_color": {
        "label": "强调色",
        "kind": "color",
        "targets": (
            ("a", "color"), ("h2", "border-color"), ("sync", "border-color"),
            ("blockquote", "border-color"),
        ),
    },
    "subtle_bg": {
        "label": "浅底色",
        "kind": "color",
        "targets": (
            ("sync", "background-color"), ("blockquote", "background"),
        ),
    },
}
TOKEN_BASE = {
    "font_family": ("container", "font-family"),
    "body_size": ("container", "font-size"),
    "line_height": ("container", "line-height"),
    "letter_spacing": ("container", "letter-spacing"),
    "paragraph_indent": ("p", "text-indent"),
    "paragraph_gap": ("p", "margin-bottom"),
    "text_color": ("container", "color"),
    "body_align": ("p", "text-align"),
    "title_color": ("title", "color"),
    "accent_color": ("a", "color"),
    "title_align": ("title", "text-align"),
    "strong_weight": ("strong", "font-weight"),
    "subtle_bg": ("sync", "background-color"),
}
_TOKEN_VALUE_MAP = {"font_family": FONT_FAMILY_STACKS}

ELEMENT_GROUPS = (
    ("标题层次", ("title", "h2", "h3", "h4")),
    ("正文与块", ("p", "blockquote", "li", "signature")),
    ("行内要素", ("strong", "em")),
)
ELEMENT_ORDER = tuple(key for _title, keys in ELEMENT_GROUPS for key in keys)
ELEMENT_SPECS = {
    "title": {"label": "主标题", "slots": ("title",)},
    "h2": {"label": "小标题", "slots": ("h2",)},
    "h3": {"label": "次级标题", "slots": ("h3",)},
    "h4": {"label": "四级标题", "slots": ("h4",)},
    "p": {"label": "正文段落", "slots": ("p",)},
    "blockquote": {"label": "引用", "slots": ("blockquote", "quote_p")},
    "li": {"label": "列表项", "slots": ("li",)},
    "signature": {"label": "署名", "slots": ("signature",)},
    "strong": {"label": "加粗文字", "slots": ("strong",)},
    "em": {"label": "强调文字", "slots": ("em",)},
}
ELEMENT_PROP_ORDER = ("font_size", "line_height", "color", "font_weight", "text_align", "text_indent")
ELEMENT_PROP_SPECS = {
    "font_size": {
        "label": "字号", "kind": "select",
        "options": _SIZE_OPTIONS,
    },
    "line_height": {
        "label": "行高", "kind": "select",
        "options": _LINE_HEIGHT_OPTIONS,
    },
    "color": {"label": "文字颜色", "kind": "color"},
    "font_weight": {
        "label": "字重", "kind": "select",
        "options": (
            ("400", "常规"), ("500", "中等"),
            ("600", "半粗"), ("700", "加粗"), ("800", "特粗"),
        ),
    },
    "text_align": {
        "label": "对齐", "kind": "select",
        "options": _ALIGN_OPTIONS,
    },
    "text_indent": {
        "label": "首行缩进", "kind": "select",
        "options": (
            ("0", "无缩进"), ("1em", "缩进 1 字符"), ("2em", "缩进 2 字符"),
        ),
    },
}
ELEMENT_PROP_CSS = {
    "font_size": "font-size",
    "line_height": "line-height",
    "color": "color",
    "font_weight": "font-weight",
    "text_align": "text-align",
    "text_indent": "text-indent",
}
ELEMENT_ALLOWED_PROPS = {
    "title": ("font_size", "line_height", "color", "font_weight", "text_align"),
    "h2": ("font_size", "line_height", "color", "font_weight", "text_align"),
    "h3": ("font_size", "line_height", "color", "font_weight", "text_align"),
    "h4": ("font_size", "line_height", "color", "font_weight", "text_align"),
    "p": ("font_size", "line_height", "color", "font_weight", "text_align", "text_indent"),
    "blockquote": ("font_size", "line_height", "color", "font_weight", "text_align", "text_indent"),
    "li": ("font_size", "line_height", "color", "font_weight", "text_align", "text_indent"),
    "signature": ("font_size", "line_height", "color", "font_weight", "text_align", "text_indent"),
    "strong": ("color", "font_weight"),
    "em": ("color", "font_weight"),
}

MARKER_VARIANTS = (
    ("inherit", "沿用预设"),
    ("plain", "普通段落"),
    ("soft", "浅底色块"),
    ("bar", "左侧色条"),
    ("card", "边框卡片"),
)
_MARKER_VARIANT_VALUES = {value for value, _label in MARKER_VARIANTS}
_MARKER_VARIANT_LABELS = dict(MARKER_VARIANTS)
ROLE_STYLE_KEYS = ("body", "lead", "sync", "scene", "signature")
ROLE_STYLE_LABELS = {
    "body": "正文",
    "lead": "导语",
    "sync": "同期声",
    "scene": "现场声",
    "signature": "署名",
}
MAX_BLOCK_STYLES = 500
BLOCK_ID_PATTERN = re.compile(r"^b[1-9]\d*$")


def marker_style_label(keyword: str, marker_style: dict) -> str:
    variant = str((marker_style or {}).get("variant") or "inherit")
    if variant == "inherit":
        return keyword
    return "%s（%s）" % (
        keyword, _MARKER_VARIANT_LABELS.get(variant, variant)
    )


def style_catalog(
    preset: str = DEFAULT_PRESET, *, markers: dict | None = None,
    tokens: dict | None = None, elements: dict | None = None,
    base_styles: dict | None = None, components: dict | None = None,
) -> list[dict]:
    """当前主题可手动套用的段落样式目录（只返回键与展示名，不下发 CSS）。

    已定制样式（主题标记关键词，以及编译后与默认正文不同的角色样式）排在前，
    默认正文置后；每项带 ``customized`` 标明是否已覆盖默认正文。
    """
    slug = get_preset(preset)
    try:
        clean_markers = validate_markers(markers)
    except ValueError:
        clean_markers = {}
    slots = compile_theme(
        slug, tokens, elements,
        base_styles=base_styles, components=components,
    )
    body_style = slots.get("p", "")
    body_key = "body"

    ordered_keywords: list[str] = []
    for keyword in semantic_rules.label_keywords():
        if keyword in clean_markers and keyword not in ordered_keywords:
            ordered_keywords.append(keyword)
    for keyword in clean_markers:
        if keyword not in ordered_keywords:
            ordered_keywords.append(keyword)
    custom_items = [
        {
            "key": "marker:" + keyword,
            "label": marker_style_label(keyword, clean_markers[keyword]),
            "group": "keyword",
            "kind": "marker",
            "customized": True,
        }
        for keyword in ordered_keywords
    ]

    customized_roles: list[dict] = []
    base_roles: list[dict] = []
    body_item = None
    for key in ROLE_STYLE_KEYS:
        item = {
            "key": key,
            "label": ROLE_STYLE_LABELS[key],
            "group": "paragraph",
            "kind": "paragraph",
            "customized": False,
        }
        if key == body_key:
            body_item = item
            continue
        role_style = slots.get(key, body_style)
        customized = _style_decls(role_style) != _style_decls(body_style)
        item["customized"] = customized
        if customized:
            customized_roles.append(item)
        else:
            base_roles.append(item)
    items = custom_items + customized_roles + base_roles
    if body_item is not None:
        items.append(body_item)
    return items
_MARKER_KEYS = frozenset({
    "variant", "background", "accent", "bold", "font_size", "text_color",
})
_MARKER_KEYWORD_RE = re.compile(r"^[\w\u3400-\u9fff]{1,20}$")
_BOX_PROPS = frozenset({
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    "padding", "padding-top", "padding-right", "padding-bottom", "padding-left",
    "background", "background-color", "border", "border-top", "border-right",
    "border-bottom", "border-left", "border-color", "border-width", "border-style",
    "border-radius", "box-shadow",
})


def _style_decls(style: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for part in (style or "").split(";"):
        if ":" not in part:
            continue
        prop, value = part.split(":", 1)
        prop = prop.strip().lower()
        value = value.strip()
        if prop and value:
            result[prop] = value
    return result


def _decls_style(decls: dict[str, str]) -> str:
    return "".join("%s:%s;" % item for item in decls.items())


def _border_color_from(value: str) -> str:
    match = re.search(r"#[0-9a-fA-F]{6}", value or "")
    return match.group(0) if match else ""


def _slot_effective(slots: dict[str, str], slot: str, prop: str, fallback: str = "") -> str:
    """读取编译后槽位的属性值，支持 margin 简写。"""
    declarations = _style_decls(slots.get(slot, ""))
    if prop in declarations:
        return declarations[prop]
    if prop.endswith("-color"):
        shorthand = declarations.get("border") or declarations.get("border-left")
        if shorthand:
            color = _border_color_from(shorthand)
            if color:
                return color
    if prop == "margin-bottom":
        margin = declarations.get("margin")
        if margin:
            parts = margin.split()
            if len(parts) >= 3:
                return parts[2]
            if len(parts) == 2:
                return parts[0]
            if parts:
                return parts[0]
    return fallback


def _seed_styles(slug: str) -> dict[str, str]:
    """内置种子槽位样式（无数据库预置时的回退）。"""
    slug = get_preset(slug)
    return {key: PRESETS[slug].get(key, "") for key in STYLE_KEYS}


def base_styles_for(slug: str, base_styles: dict | None = None) -> dict[str, str]:
    """解析主题基础槽位：优先数据库预置样式，缺失槽位回退内置种子。"""
    slug = get_preset(slug)
    seed = _seed_styles(slug)
    if not base_styles:
        return seed
    try:
        cleaned = validate_styles(base_styles)
    except ValueError:
        cleaned = {}
    return {key: cleaned.get(key, seed.get(key, "")) for key in STYLE_KEYS}


def marker_defaults(
    base: str, tokens: dict | None = None, elements: dict | None = None, *,
    base_styles: dict | None = None, components: dict | None = None,
) -> dict[str, str]:
    """标记块未显式填写颜色时的主题默认色。"""
    slots = compile_theme(
        base, tokens, elements, base_styles=base_styles, components=components
    )
    sync = _style_decls(slots.get("sync", ""))
    background = sync.get("background-color") or sync.get("background") or "#f5f7fa"
    accent = (
        sync.get("border-color")
        or _border_color_from(sync.get("border-left", ""))
        or _border_color_from(sync.get("border", ""))
        or "#9bb7d4"
    )
    conf = validate_components(components) if components is not None else default_components()
    highlight = conf.get("highlight")
    if highlight == "accent":
        accent = _slot_effective(slots, "a", "color") or accent
    radius = "6px" if highlight == "radius" else ""
    return {
        "background": background,
        "accent": accent,
        "text_color": _slot_effective(slots, "p", "color")
        or _slot_effective(slots, "container", "color") or "#333333",
        "font_size": _slot_effective(slots, "p", "font-size")
        or _slot_effective(slots, "container", "font-size") or "16px",
        "radius": radius,
    }


def validate_markers(raw: dict | None) -> dict[str, dict]:
    """校验按标记关键词配置的块样式；空值表示沿用预设。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("标记块样式格式不正确")
    cleaned: dict[str, dict] = {}
    for key, value in raw.items():
        keyword = str(key or "").strip()
        if not _MARKER_KEYWORD_RE.fullmatch(keyword):
            raise ValueError("标记关键词格式不正确：%s" % keyword)
        if not isinstance(value, dict):
            raise ValueError("%s 的标记块样式格式不正确" % keyword)
        unknown = [name for name in value if name not in _MARKER_KEYS]
        if unknown:
            raise ValueError("%s 的标记块样式含未知字段：%s" % (keyword, unknown[0]))
        variant = str(value.get("variant") or "inherit").strip()
        if variant not in _MARKER_VARIANT_VALUES:
            raise ValueError("%s 的块样式不在可选范围内" % keyword)
        background = str(value.get("background") or "").strip()
        accent = str(value.get("accent") or "").strip()
        for label, color in (("底色", background), ("强调色", accent)):
            if color and not _HEX_COLOR.fullmatch(color):
                raise ValueError("%s 的%s需为 #RRGGBB 格式的颜色" % (keyword, label))
        font_size = str(value.get("font_size") or "").strip()
        text_color = str(value.get("text_color") or "").strip()
        if font_size and font_size not in _SIZE_VALUES:
            raise ValueError("%s 的字号不在可选范围内" % keyword)
        if text_color and not _HEX_COLOR.fullmatch(text_color):
            raise ValueError("%s 的文字颜色需为 #RRGGBB 格式的颜色" % keyword)
        if variant in ("inherit", "plain"):
            background = ""
            accent = ""
        bold = bool(value.get("bold"))
        if variant == "inherit" and not (bold or font_size or text_color):
            continue
        item = {
            "variant": variant,
            "background": background,
            "accent": accent,
            "bold": bold,
        }
        if font_size:
            item["font_size"] = font_size
        if text_color:
            item["text_color"] = text_color
        cleaned[keyword] = item
    return cleaned


def marker_prefix_pattern(keyword: str) -> re.Pattern:
    """匹配自定义标记关键词的常见段首写法（括号标记或关键词加冒号）。"""
    escaped = re.escape(keyword)
    return re.compile(
        r"^(?:【\s*%s\s*】|\[\s*%s\s*\]|［\s*%s\s*］|"
        r"（\s*%s\s*）|\(\s*%s\s*\)|%s\s*[：:])"
        % (escaped, escaped, escaped, escaped, escaped, escaped)
    )


def detect_marker_keyword(text: str, keywords) -> tuple[str, str]:
    """按关键词长度倒序匹配段首标记，返回 (关键词, 标记前缀)。"""
    stripped = (text or "").lstrip()
    if not stripped:
        return "", ""
    for keyword in sorted(set(keywords or ()), key=len, reverse=True):
        match = marker_prefix_pattern(keyword).match(stripped)
        if match:
            return keyword, match.group(0)
    return "", ""


_MARKER_BRACKET_PAIRS = {
    "【": "】",
    "［": "］",
    "[": "]",
    "（": "）",
    "(": ")",
}


def marker_enclosing_suffix_len(text: str, marker: str) -> int:
    """段首标记用了未闭合左括号时，返回段尾配对右括号（含尾随空白）应剥离的长度。

    例如 ``【同期声 职务 姓名：内容】`` 的 marker 为 ``【同期声 职务 姓名：``，
    仅删前缀会残留句尾 ``】``；这里在左右括号配对平衡时把该右括号一并清洗。
    """
    stripped = (text or "").lstrip()
    marker = marker or ""
    if not stripped or not marker or not stripped.startswith(marker):
        return 0
    open_char = stripped[0]
    close_char = _MARKER_BRACKET_PAIRS.get(open_char)
    if not close_char or close_char in marker:
        return 0
    # 仅处理括号配对平衡的段落，避免误删正文中的孤立右括号。
    if stripped.count(open_char) != stripped.count(close_char):
        return 0
    right = stripped.rstrip(" \t\u3000")
    if len(right) <= len(marker) or not right.endswith(close_char):
        return 0
    return len(stripped) - (len(right) - 1)


_MARKER_OPENERS = "【［[（("
_MARKER_CLOSERS = "】］]）)"


def marker_attribution(marker: str, keyword: str) -> tuple[str, str]:
    """从段首标记中取出标签关键词与内容之间的职务/姓名信息及分隔冒号。

    返回 ``(attribution, separator)``；没有额外信息时返回 ``("", "")``。
    例：``【同期声 职务 姓名：`` -> ``("职务 姓名", "：")``，
    ``【同期声 张三】`` -> ``("张三", "：")``。
    """
    value = (marker or "").strip()
    keyword = (keyword or "").strip()
    if not value or not keyword:
        return "", ""
    if value[:1] in _MARKER_OPENERS:
        value = value[1:].lstrip(" \t\u3000")
    if not value.startswith(keyword):
        return "", ""
    value = value[len(keyword):].rstrip(" \t\u3000")
    while value and value[-1] in _MARKER_CLOSERS:
        value = value[:-1].rstrip(" \t\u3000")
    separator = ""
    if value and value[-1] in "：:":
        separator = value[-1]
        value = value[:-1]
    value = value.strip(" \t\u3000")
    if not value:
        return "", ""
    return value, separator or "："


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


def token_base_values(slug: str, *, base_styles: dict | None = None) -> dict[str, str]:
    """各全局 token 在基础预置中的基础显示值，供管理页显示“跟随预置”。"""
    base_slots = base_styles_for(slug, base_styles)
    values = {key: _token_base_value(base_slots, key) for key in TOKEN_ORDER}
    stack_to_key = {stack: key for key, stack in FONT_FAMILY_STACKS.items()}
    values["font_family"] = stack_to_key.get(values.get("font_family", ""), "")
    for key, value in list(values.items()):
        spec = TOKEN_SPECS[key]
        if spec["kind"] == "select":
            values[key] = dict(spec["options"]).get(value, value)
    return values


def element_defaults(
    base: str, tokens: dict | None = None, *,
    base_styles: dict | None = None, components: dict | None = None,
) -> dict[str, dict[str, str]]:
    """元素级属性为空时实际继承到的值（基础预置 + 全局正文级联）。"""
    slots = compile_theme(
        base, tokens, {}, base_styles=base_styles, components=components
    )
    container = _style_decls(slots.get("container", ""))
    fallbacks = {
        "font-size": container.get("font-size", ""),
        "line-height": container.get("line-height", ""),
        "color": container.get("color", ""),
        "font-weight": container.get("font-weight", "400"),
        "text-align": container.get("text-align", "left"),
    }
    values: dict[str, dict[str, str]] = {}
    for key in ELEMENT_ORDER:
        slot = ELEMENT_SPECS[key]["slots"][-1]
        values[key] = {}
        for prop in ELEMENT_ALLOWED_PROPS.get(key, ()):
            css_prop = ELEMENT_PROP_CSS[prop]
            fallback = "0" if prop == "text_indent" else fallbacks.get(css_prop, "")
            values[key][prop] = _slot_effective(slots, slot, css_prop, fallback)
    return values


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


def validate_elements(raw: dict | None) -> dict[str, dict[str, str]]:
    """校验元素级覆盖样式；空值表示继承全局正文与基础预设。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("元素样式格式不正确")
    cleaned: dict[str, dict[str, str]] = {}
    for key, value in raw.items():
        if key not in ELEMENT_SPECS:
            raise ValueError("未知元素样式：%s" % key)
        if not isinstance(value, dict):
            raise ValueError("%s 的元素样式格式不正确" % ELEMENT_SPECS[key]["label"])
        item: dict[str, str] = {}
        allowed_props = ELEMENT_ALLOWED_PROPS.get(key, ())
        for prop, raw_value in value.items():
            if prop not in allowed_props:
                raise ValueError(
                    "%s 的元素样式不支持属性：%s" % (ELEMENT_SPECS[key]["label"], prop)
                )
            text = str(raw_value or "").strip()
            if not text:
                continue
            spec = ELEMENT_PROP_SPECS[prop]
            if spec["kind"] == "color":
                if not _HEX_COLOR.fullmatch(text):
                    raise ValueError(
                        "%s的%s需为 #RRGGBB 格式的颜色"
                        % (ELEMENT_SPECS[key]["label"], spec["label"])
                    )
            else:
                allowed = {option[0] for option in spec["options"]}
                if text not in allowed:
                    raise ValueError(
                        "%s的%s不在可选范围内"
                        % (ELEMENT_SPECS[key]["label"], spec["label"])
                    )
            item[prop] = text
        if item:
            cleaned[key] = item
    return cleaned


def _apply_token_slots(
    slots: dict[str, str], tokens: dict[str, str]
) -> dict[str, str]:
    updates: dict[str, list[tuple[str, str]]] = {}
    for key in TOKEN_ORDER:
        value = tokens.get(key)
        if not value:
            continue
        value = _TOKEN_VALUE_MAP.get(key, {}).get(value, value)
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


def _apply_element_slots(
    slots: dict[str, str], elements: dict[str, dict[str, str]]
) -> dict[str, str]:
    updates: dict[str, list[tuple[str, str]]] = {}
    for key in ELEMENT_ORDER:
        item = elements.get(key) or {}
        for prop in ELEMENT_PROP_ORDER:
            value = item.get(prop)
            if not value:
                continue
            for slot in ELEMENT_SPECS[key]["slots"]:
                updates.setdefault(slot, []).append((ELEMENT_PROP_CSS[prop], value))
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


def _apply_component_slots(slots: dict[str, str], components: dict) -> dict[str, str]:
    """把白名单组件配置落到固定槽位；组件只调整受控属性，不拼接任意 CSS。"""
    conf = validate_components(components)
    result = dict(slots)

    def decls(slot: str) -> dict[str, str]:
        return _style_decls(result.get(slot, ""))

    def put(slot: str, values: dict[str, str]) -> None:
        result[slot] = _decls_style(values)

    accent = _slot_effective(result, "a", "color") or "#1d5caf"
    sync = _style_decls(result.get("sync", ""))
    subtle = sync.get("background-color") or sync.get("background") or "#f4f6f9"
    text_color = (
        _slot_effective(result, "p", "color")
        or _slot_effective(result, "container", "color") or "#333333"
    )

    def apply_box(slot: str, mode: str) -> None:
        if mode not in ("bar", "card"):
            return
        values = decls(slot)
        values["padding"] = "8px 12px"
        values["background-color"] = subtle
        if mode == "bar":
            values["border-left"] = "3px solid " + accent
        else:
            values["border"] = "1px solid " + accent
            values["border-radius"] = "6px"
        put(slot, values)

    apply_box("lead", str(conf["lead"]))
    apply_box("signature", str(conf["signature"]))

    quote_mode = str(conf["quote"])
    quote = decls("blockquote")
    if quote_mode == "plain":
        for name in list(quote):
            if name in _BOX_PROPS or name.startswith("border"):
                quote.pop(name, None)
        quote["margin"] = "1em 0"
        quote["padding"] = "0"
        quote.setdefault("color", text_color)
    elif quote_mode == "card":
        quote["padding"] = "12px 16px"
        quote.pop("background", None)
        quote["background-color"] = subtle
        quote.pop("border-left", None)
        quote["border"] = "1px solid " + accent
        quote["border-radius"] = "6px"
    else:
        quote.setdefault("padding", "10px 14px")
        quote.pop("background", None)
        quote["background-color"] = subtle
        quote.pop("border", None)
        quote["border-left"] = "3px solid " + accent
    put("blockquote", quote)

    heading_mode = str(conf["heading"])
    if heading_mode == "bar":
        for slot in ("h2", "h3"):
            values = decls(slot)
            values["border-left"] = "4px solid " + accent
            values["padding-left"] = "10px"
            put(slot, values)
    elif heading_mode == "underline":
        values = decls("h2")
        values["border-bottom"] = "1px solid " + accent
        values["padding-bottom"] = "6px"
        put("h2", values)

    divider_mode = str(conf["divider"])
    hr = decls("hr")
    color = _border_color_from(hr.get("border-top", "")) or "#d9dee5"
    if divider_mode == "short":
        result["hr"] = "border:0;border-top:2px solid %s;width:40px;margin:1.6em auto;" % accent
    elif divider_mode == "dashed":
        result["hr"] = "border:0;border-top:1px dashed %s;margin:1.6em 0;" % color
    else:
        result["hr"] = "border:0;border-top:1px solid %s;margin:1.6em 0;" % color

    if str(conf["image"]) == "block":
        values = decls("img")
        values["display"] = "block"
        values["margin"] = "1em auto"
        values["padding"] = "10px 14px"
        values["text-align"] = "center"
        put("img", values)

    table_conf = conf["table"]
    if isinstance(table_conf, dict) and table_conf.get("variant") == "plain":
        for slot in ("th", "td"):
            values = decls(slot)
            for name in list(values):
                if name == "border" or name.startswith("border-"):
                    values.pop(name, None)
            values["border"] = "0"
            if slot == "th":
                values.pop("background", None)
                values.pop("background-color", None)
            put(slot, values)
    return result


def compile_theme(
    base: str, tokens: dict | None = None, elements: dict | None = None, *,
    base_styles: dict | None = None, components: dict | None = None,
) -> dict[str, str]:
    """编译主题：基础预置 → 全局正文级联 → 元素级覆盖 → 组件外观；不叠加任意 CSS。"""
    slug = get_preset(base)
    styles = base_styles_for(slug, base_styles)
    styles = _apply_token_slots(styles, validate_tokens(tokens))
    styles = _apply_element_slots(styles, validate_elements(elements))
    if components is not None:
        styles = _apply_component_slots(styles, components)
    return styles


def theme_accent(
    base: str, tokens: dict | None = None, elements: dict | None = None, *,
    base_styles: dict | None = None, components: dict | None = None,
) -> str:
    """主题强调色（用于扩展主题选择与组件序号着色）。"""
    slots = compile_theme(
        base, tokens, elements, base_styles=base_styles, components=components
    )
    return _slot_effective(slots, "a", "color") or "#1d5caf"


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
        if tag in DROP_CONTENT_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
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


_TITLE_RECURSE_TAGS = frozenset({
    "div", "section", "article", "header", "footer", "aside", "main", "figure",
    "blockquote", "ul", "ol", "li", "table", "thead", "tbody", "tfoot", "tr",
    "td", "th", "dl", "dt", "dd", "figcaption",
})


def _node_plain_text(nodes: list) -> str:
    parts: list[str] = []
    for node in nodes:
        if isinstance(node, str):
            parts.append(node)
        elif node.tag == "br":
            parts.append("\n")
        else:
            parts.append(_node_plain_text(node.children))
    return "".join(parts)


def _strip_duplicate_title_nodes(
    nodes: list, title: str, *, allow_text: bool = False
) -> tuple[list, int]:
    """移除整块文本等于元数据标题的旧标题块；保留正文句子里的同名片段。"""
    kept: list = []
    removed = 0
    for node in nodes:
        if isinstance(node, str):
            if allow_text and node.strip() and semantic_rules.title_block_matches(node, title):
                removed += 1
                continue
            kept.append(node)
            continue
        if node.tag in BLOCK_TAGS:
            text = _node_plain_text(node.children)
            if text.strip() and semantic_rules.title_block_matches(text, title):
                removed += 1
                continue
        if node.tag in _TITLE_RECURSE_TAGS:
            node.children, count = _strip_duplicate_title_nodes(
                node.children, title, allow_text=False
            )
            removed += count
        kept.append(node)
    return kept, removed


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
        markers: dict | None = None,
        elements: dict | None = None,
        base_styles: dict | None = None,
        components: dict | None = None,
        decorations: dict | None = None,
        strip_markers: bool = True,
        info_mode: str = INFO_SPEAKER,
        exclude_roles=None,
        block_styles: dict | None = None,
        exclude_blocks=None,
        editor_targets: bool = False,
    ) -> None:
        self.slug = preset if preset in PRESETS else DEFAULT_PRESET
        self.editor_targets = bool(editor_targets)
        self.components = (
            validate_components(components) if components is not None
            else default_components()
        )
        try:
            self.decorations = validate_decorations(decorations)
        except ValueError:
            self.decorations = default_decorations()
        self.slots = compile_theme(
            self.slug, tokens, elements,
            base_styles=base_styles, components=components,
        )
        self.preset = {**PRESETS[self.slug], **self.slots}
        self._accent_color = _slot_effective(self.slots, "a", "color") or "#1d5caf"
        self._number_headings = self.components.get("heading") == "number"
        self._heading_seq = 0
        table_conf = self.components.get("table") or {}
        self._table_wrap = bool(
            isinstance(table_conf, dict) and table_conf.get("wrap")
        )
        try:
            self.markers = validate_markers(markers)
        except ValueError:
            self.markers = {}
        self._marker_defaults = marker_defaults(
            self.slug, tokens, elements,
            base_styles=base_styles, components=components,
        )
        self.strip_markers = strip_markers
        self.info_mode = info_mode if info_mode in INFO_MODES else INFO_SPEAKER
        self.exclude_roles = frozenset(exclude_roles or ())
        self.block_styles = {
            str(key): str(value)
            for key, value in (block_styles or {}).items()
            if isinstance(key, str) and isinstance(value, str)
        }
        self.exclude_blocks = {
            str(block_id) for block_id in (exclude_blocks or ())
            if isinstance(block_id, str) and block_id
        }
        self._style_keys = set(ROLE_STYLE_KEYS) | {
            "marker:%s" % keyword for keyword in self.markers
        }
        self.image_count = 0
        self.table_count = 0
        self.link_count = 0
        self.marker_count = 0
        self.marker_stripped = 0
        self.block_records: list[dict] = []
        self._block_seq = 0
        self.manual_style_count = 0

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

    def _drop_suffix(self, nodes: list, count: int) -> int:
        for index in range(len(nodes) - 1, -1, -1):
            if count <= 0:
                break
            node = nodes[index]
            if isinstance(node, str):
                if count >= len(node):
                    count -= len(node)
                    nodes[index] = ""
                else:
                    nodes[index] = node[: len(node) - count]
                    count = 0
            elif node.tag != "br":
                count = self._drop_suffix(node.children, count)
        return count

    def _with_bold(self, style: str) -> str:
        decls = _style_decls(style)
        decls["font-weight"] = "700"
        return _decls_style(decls)

    def _apply_marker_text(self, decls: dict[str, str], marker_style: dict) -> None:
        if marker_style.get("font_size"):
            decls["font-size"] = marker_style["font_size"]
        if marker_style.get("text_color"):
            decls["color"] = marker_style["text_color"]
        if marker_style.get("bold"):
            decls["font-weight"] = "700"

    def _target_attr(self, target: str) -> str:
        """设计器编辑态目标标识；发布渲染不输出。"""
        if not self.editor_targets or not target:
            return ""
        return ' data-ws-target="%s"' % html.escape(str(target), quote=True)

    def _role_style(self, role_key: str) -> str:
        if role_key == "body" or role_key not in ROLE_SLOTS:
            return self.preset["p"]
        return self.slots.get(role_key) or self.preset["p"]

    def _block_decoration(self, slot: str) -> dict:
        if slot not in BLOCK_DECORATION_ORDER:
            return {}
        blocks = self.decorations.get("blocks") or {}
        return blocks.get(slot) or {}

    def _marker_decoration(self, keyword: str) -> dict:
        if not keyword:
            return {}
        markers = self.decorations.get("markers") or {}
        return markers.get(keyword) or {}

    def _apply_decoration_style(self, style: str, dec: dict) -> str:
        asset = (dec or {}).get("asset") or "none"
        if asset in ("none", "label", ""):
            return style
        color = dec.get("color") or self._accent_color
        background = dec.get("background") or _tint_hex(color, 0.88)
        decls = _style_decls(style)
        if asset == "left-bar":
            decls["border-left"] = "4px solid " + color
            decls["padding-left"] = "10px"
        elif asset == "top-line":
            decls["border-top"] = "2px solid " + color
            decls["padding-top"] = "6px"
        elif asset == "bottom-line":
            decls["border-bottom"] = "2px solid " + color
            decls["padding-bottom"] = "6px"
        elif asset == "dashed-box":
            decls["border"] = "1px dashed " + color
            decls["padding"] = "8px 12px"
        elif asset == "card":
            decls["border"] = "1px solid " + color
            decls["border-radius"] = "6px"
            decls["padding"] = "8px 12px"
        if asset in ("left-bar", "top-line", "bottom-line", "dashed-box", "card"):
            if dec.get("background"):
                decls["background-color"] = dec["background"]
            elif asset == "card":
                decls["background-color"] = background
            elif asset == "dashed-box":
                decls.setdefault("background-color", background)
        return _decls_style(decls)

    def _decoration_label_html(self, dec: dict, default_label: str = "") -> str:
        if not (dec or {}) or dec.get("asset") != "label":
            return ""
        label = dec.get("label") or default_label
        if not label:
            return ""
        color = dec.get("color") or self._accent_color
        return (
            '<span style="display:inline-block;margin-right:6px;padding:1px 6px;'
            'border-radius:2px;background-color:%s;color:#ffffff;font-size:12px;'
            'line-height:1.4;font-weight:600;vertical-align:middle;">%s</span>'
            % (color, html.escape(label, quote=False))
        )

    def _apply_block_style(self, style: str, slot: str) -> str:
        return self._apply_decoration_style(style, self._block_decoration(slot))

    def _block_label_html(self, slot: str) -> str:
        default_label = (
            BLOCK_DECORATION_SPECS[slot]["default_label"]
            if slot in BLOCK_DECORATION_SPECS else ""
        )
        return self._decoration_label_html(
            self._block_decoration(slot), default_label
        )

    def _render_marker_paragraph(
        self, style: str, marker_style: dict, nodes: list, out: list[str],
        target: str = "", keyword: str = "",
    ) -> None:
        variant = marker_style.get("variant") or "inherit"
        target_attr = self._target_attr(target)
        dec = self._marker_decoration(keyword)
        label_html = self._decoration_label_html(dec, "标记")
        if variant == "inherit":
            decls = _style_decls(style)
            self._apply_marker_text(decls, marker_style)
            style = self._apply_decoration_style(_decls_style(decls), dec)
            out.append('<p style="%s"%s>%s%s</p>' % (
                style, target_attr, label_html, self.inline(nodes)))
            return
        inner = _style_decls(style)
        for name in list(inner):
            if name in _BOX_PROPS:
                inner.pop(name, None)
        inner["margin"] = "0"
        self._apply_marker_text(inner, marker_style)
        inner_style = _decls_style(inner)
        if variant == "plain":
            base_decls = _style_decls(style)
            for name in list(base_decls):
                if name in _BOX_PROPS and name != "margin" and not name.startswith("margin-"):
                    base_decls.pop(name, None)
            self._apply_marker_text(base_decls, marker_style)
            plain_style = self._apply_decoration_style(_decls_style(base_decls), dec)
            out.append('<p style="%s"%s>%s%s</p>' % (
                plain_style, target_attr, label_html, self.inline(nodes)))
            return
        base_decls = _style_decls(style)
        box: dict[str, str] = {}
        margin = base_decls.get("margin")
        if not margin:
            margin = "0 0 1em"
        box["margin"] = margin
        box["padding"] = "8px 12px"
        background = marker_style.get("background") or self._marker_defaults["background"]
        accent = marker_style.get("accent") or self._marker_defaults["accent"]
        if variant in ("soft", "bar", "card"):
            box["background-color"] = background
        if variant == "bar":
            box["border-left"] = "4px solid " + accent
        if variant == "card":
            box["border"] = "1px solid " + accent
            box["border-radius"] = "6px"
        elif self._marker_defaults.get("radius"):
            box["border-radius"] = self._marker_defaults["radius"]
        box_style = self._apply_decoration_style(_decls_style(box), dec)
        out.append('<section style="%s"%s><p style="%s">%s%s</p></section>' % (
            box_style, target_attr, inner_style, label_html, self.inline(nodes)))

    def paragraph(
        self, nodes: list, *, quote: bool, out: list[str], extra_style: str = ""
    ) -> None:
        text = self.text(nodes)
        _kind, role, marker = semantic_rules.classify_text(text)
        block_id = ""
        included = True
        if not quote:
            self._block_seq += 1
            block_id = "b%d" % self._block_seq
            included = block_id not in self.exclude_blocks
        if role in self.exclude_roles:
            return
        semantic_keyword = semantic_rules.label_keyword(text) if marker else ""
        keyword = semantic_keyword if semantic_keyword in self.markers else ""
        custom_keyword = ""
        if not keyword and self.markers:
            custom_keyword, custom_marker = detect_marker_keyword(
                text, self.markers.keys()
            )
            if custom_keyword:
                keyword = custom_keyword
                if not marker:
                    marker = custom_marker
        if marker and included:
            self.marker_count += 1
            if self.strip_markers:
                stripped = text.lstrip()
                if stripped.startswith(marker):
                    prefix = len(text) - len(stripped) + len(marker)
                    suffix = marker_enclosing_suffix_len(text, marker)
                    replacement = ""
                    if self.info_mode == INFO_SPEAKER:
                        attribution, separator = marker_attribution(
                            marker, semantic_keyword or custom_keyword
                        )
                        if attribution:
                            replacement = attribution + separator
                    self._drop_prefix(nodes, prefix)
                    if suffix:
                        self._drop_suffix(nodes, suffix)
                    if replacement:
                        nodes.insert(0, replacement)
                    self.marker_stripped += 1
        role_key = role if role in ROLE_STYLE_LABELS else "body"
        auto_key = ("marker:%s" % keyword) if keyword else role_key
        auto_label = (
            marker_style_label(keyword, self.markers[keyword]) if keyword
            else ROLE_STYLE_LABELS.get(role_key, "正文")
        )
        override_key = ""
        override_marker = None
        if block_id:
            candidate = self.block_styles.get(block_id)
            if candidate in self._style_keys:
                override_key = candidate
        used_key = override_key or auto_key
        used_label = auto_label
        manual = bool(override_key)
        if override_key and override_key.startswith("marker:"):
            override_keyword = override_key[len("marker:"):]
            override_marker = self.markers.get(override_keyword)
            if override_marker:
                used_label = marker_style_label(override_keyword, override_marker)
            else:
                override_key = ""
                override_marker = None
                used_key = auto_key
                used_label = auto_label
                manual = False
        elif override_key:
            used_label = ROLE_STYLE_LABELS.get(override_key, "正文")
        if included:
            style = self.preset["quote_p" if quote else "p"]
            if role in ROLE_SLOTS:
                style = self.slots.get(role) or style
            style = merge_inline_style(style, extra_style)
            p_target = "quote_p" if quote else used_key
            if override_key and override_key.startswith("marker:"):
                override_role = semantic_rules.role_for_keyword(
                    override_key[len("marker:"):]
                )
                self._render_marker_paragraph(
                    self._role_style(override_role), override_marker, nodes, out,
                    target=p_target, keyword=override_keyword,
                )
            elif override_key:
                override_style = self._role_style(override_key)
                block_slot = p_target if p_target in BLOCK_DECORATION_ORDER else ""
                if block_slot:
                    override_style = self._apply_block_style(override_style, block_slot)
                label_html = self._block_label_html(block_slot) if block_slot else ""
                out.append('<p style="%s"%s>%s%s</p>' % (
                    override_style, self._target_attr(p_target),
                    label_html, self.inline(nodes)))
            else:
                marker_style = self.markers.get(keyword) if keyword else None
                if marker_style:
                    self._render_marker_paragraph(
                        style, marker_style, nodes, out, target=p_target,
                        keyword=keyword,
                    )
                else:
                    block_slot = p_target if p_target in BLOCK_DECORATION_ORDER else ""
                    if block_slot:
                        style = self._apply_block_style(style, block_slot)
                    label_html = self._block_label_html(block_slot) if block_slot else ""
                    out.append('<p style="%s"%s>%s%s</p>' % (
                        style, self._target_attr(p_target), label_html,
                        self.inline(nodes)))
        if block_id:
            plain = " ".join(self.text(nodes).split())
            excerpt = plain if len(plain) <= 80 else plain[:79] + "…"
            self.block_records.append({
                "id": block_id,
                "index": len(self.block_records),
                "text": excerpt or "（空段落）",
                "auto_style": auto_key,
                "auto_label": auto_label,
                "style_key": used_key,
                "style_label": used_label,
                "manual": manual,
                "overridable": True,
                "included": included,
            })
            if manual and included:
                self.manual_style_count += 1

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
                heading_html = self.inline(node.children)
                if wrapper == "h2" and self._number_headings:
                    self._heading_seq += 1
                    heading_html = (
                        '<span style="font-weight:700;color:%s;">%02d</span>&nbsp;%s'
                        % (self._accent_color, self._heading_seq, heading_html)
                    )
                block_slot = wrapper if wrapper in BLOCK_DECORATION_ORDER else ""
                if block_slot:
                    style = self._apply_block_style(style, block_slot)
                    heading_html = self._block_label_html(block_slot) + heading_html
                out.append('<%s style="%s"%s>%s</%s>' % (
                    wrapper, style, self._target_attr(wrapper), heading_html, wrapper))
            elif tag == "blockquote":
                flush()
                style = merge_inline_style(self.preset["blockquote"], node.attrs.get("style", ""))
                style = self._apply_block_style(style, "blockquote")
                out.append('<section style="%s"%s>%s%s</section>' % (
                    style, self._target_attr("blockquote"),
                    self._block_label_html("blockquote"),
                    self.blocks(node.children, quote=True)))
            elif tag in ("ul", "ol"):
                flush()
                out.append(self.list_block(node, ordered=(tag == "ol")))
            elif tag == "li":
                flush()
                out.append(self.list_item(node))
            elif tag == "pre":
                flush()
                style = merge_inline_style(self.preset["pre"], node.attrs.get("style", ""))
                out.append('<pre style="%s"%s>%s</pre>' % (
                    style, self._target_attr("pre"),
                    html.escape(self.pre_text(node), quote=False)))
            elif tag == "hr":
                flush()
                base_style = merge_inline_style(self.preset["hr"], node.attrs.get("style", ""))
                dec = self.decorations.get("divider") or {}
                asset = dec.get("asset") or "none"
                color = dec.get("color") or self._accent_color
                target = self._target_attr("hr")
                if asset == "dots":
                    out.append(
                        '<p style="margin:1.6em 0;text-align:center;color:%s;'
                        'font-size:14px;line-height:1;letter-spacing:8px;"%s>· · ·</p>'
                        % (color, target)
                    )
                elif asset == "diamond":
                    out.append(
                        '<p style="margin:1.6em 0;text-align:center;color:%s;'
                        'font-size:14px;line-height:1;"%s>◆</p>' % (color, target)
                    )
                elif asset == "short":
                    out.append(
                        '<section style="margin:1.6em auto;width:56px;'
                        'border-top:2px solid %s;"%s></section>' % (color, target)
                    )
                else:
                    out.append('<hr style="%s"%s>' % (base_style, target))
            elif tag == "table":
                flush()
                out.append(self.table(node))
            elif tag == "figcaption":
                flush()
                style = merge_inline_style(self.preset["figcaption"], node.attrs.get("style", ""))
                out.append('<p style="%s"%s>%s</p>' % (
                    style, self._target_attr("figcaption"), self.inline(node.children)))
            elif tag == "dl":
                flush()
                out.append(self.blocks(node.children, quote=quote))
            elif tag == "dt":
                flush()
                style = merge_inline_style(self.preset["p"], node.attrs.get("style", ""))
                out.append('<p style="%s"%s><strong style="%s">%s</strong></p>' % (
                    style, self._target_attr("p"), self.preset["strong"],
                    self.inline(node.children)))
            elif tag == "dd":
                flush()
                style = merge_inline_style(self.preset["p"], node.attrs.get("style", ""))
                out.append('<p style="%s"%s>%s</p>' % (
                    style, self._target_attr("p"), self.inline(node.children)))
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
                out.append('<span style="%s"%s>【图片：%s（请在编辑器后台重新上传）】</span>' % (
                    self.preset["img"], self._target_attr("img"),
                    html.escape(alt, quote=False)))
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
        return '<%s style="%s"%s>%s</%s>' % (
            wrapper, style, self._target_attr(wrapper), "".join(items), wrapper)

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
        style = self._apply_block_style(style, "li")
        label_html = self._block_label_html("li")
        content = "<br>".join(parts) if parts else "<br>"
        return '<li style="%s"%s>%s%s</li>' % (
            style, self._target_attr("li"), label_html, content)

    def _li(self, nodes: list) -> str:
        inner = self.inline(nodes)
        style = self._apply_block_style(self.preset["li"], "li")
        content = inner if inner.strip() else "<br>"
        return '<li style="%s"%s>%s%s</li>' % (
            style, self._target_attr("li"), self._block_label_html("li"), content)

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
                    captions.append('<p style="%s"%s>%s</p>' % (
                        style, self._target_attr("figcaption"),
                        self.inline(child.children)))
                elif child.tag == "tr":
                    rows.append(self._row(child))
                elif child.tag in ("thead", "tbody", "tfoot"):
                    collect_rows(child)

        collect_rows(node)
        style = merge_inline_style(self.preset["table"], node.attrs.get("style", ""))
        body = '<table style="%s"%s><tbody>%s</tbody></table>' % (
            style, self._target_attr("table"), "".join(rows))
        result = "".join(captions) + body
        if self._table_wrap:
            return '<section style="overflow-x:auto;">%s</section>' % result
        return result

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


_SIGNATURE_P = re.compile(r'<p style="([^"]*)"([^>]*)>(.*?)</p>', re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


def _apply_signature_style(
    body: str, slots: dict[str, str], *, editor_targets: bool = False,
    decorations: dict | None = None,
) -> str:
    """末尾一至两个顶层正文段落命中署名规则时套用署名样式。"""
    style = slots.get(ROLE_SIGNATURE)
    if not style:
        return body
    # 只匹配根 section 的直接子段落；块引用/标记块内部的 p 不参与署名判定。
    depth = 0
    top_starts: set[int] = set()
    for event in re.finditer(r"<section\b[^>]*>|</section>|<p\b[^>]*>", body):
        text = event.group(0)
        if text.startswith("<section"):
            depth += 1
        elif text == "</section>":
            depth = max(0, depth - 1)
        elif depth == 1:
            top_starts.add(event.start())
    matches = [m for m in _SIGNATURE_P.finditer(body) if m.start() in top_starts]
    for match in reversed(matches[-2:]):
        text = html.unescape(_TAG_RE.sub("", match.group(3))).strip()
        if not text:
            continue
        if semantic_rules.classify_text(text)[1] != ROLE_BODY:
            continue
        if semantic_rules.is_signature(text):
            merged = merge_inline_style(style, match.group(1))
            attrs = match.group(2) or ""
            if editor_targets:
                attrs = re.sub(r'\sdata-ws-target="[^"]*"', "", attrs)
                attrs += ' data-ws-target="signature"'
            stamp_html = ""
            dec = (decorations or {}).get("signature") or {}
            if dec.get("asset") == "stamp":
                label = dec.get("label") or DECORATION_SPECS["signature"]["default_label"]
                stamp_color = dec.get("color") or _slot_effective(slots, "a", "color") or "#1d5caf"
                stamp_html = (
                    '<span style="display:inline-block;margin-right:8px;padding:1px 6px;'
                    'border:1px solid %s;border-radius:2px;color:%s;font-size:12px;'
                    'line-height:1.4;font-weight:600;vertical-align:middle;">%s</span>'
                    % (stamp_color, stamp_color, html.escape(label, quote=False))
                )
            replacement = '<p style="%s"%s>%s%s</p>' % (
                merged, attrs, stamp_html, match.group(3))
            return body[: match.start()] + replacement + body[match.end():]
    return body


def render_article(
    title: str,
    content: str,
    preset: str = DEFAULT_PRESET,
    *,
    tokens: dict | None = None,
    markers: dict | None = None,
    elements: dict | None = None,
    base_styles: dict | None = None,
    components: dict | None = None,
    decorations: dict | None = None,
    strip_markers: bool = True,
    info_mode: str = INFO_SPEAKER,
    dedupe_title: bool = True,
    exclude_roles=None,
    block_styles: dict | None = None,
    exclude_blocks=None,
    label: str | None = None,
    editor_targets: bool = False,
) -> dict:
    """渲染正文（不含稿件标题），返回可安全嵌入页面的 HTML 与统计信息。"""
    slug = get_preset(preset)
    catalog = style_catalog(
        slug, markers=markers, tokens=tokens, elements=elements,
        base_styles=base_styles, components=components,
    )
    renderer = _Renderer(
        slug, tokens=tokens, markers=markers, elements=elements,
        base_styles=base_styles, components=components, decorations=decorations,
        strip_markers=strip_markers, info_mode=info_mode,
        exclude_roles=exclude_roles, block_styles=block_styles,
        exclude_blocks=exclude_blocks, editor_targets=editor_targets,
    )
    content = semantic_rules.strip_leading_title_html(content or "", title or "")
    root = _parse(content)
    duplicate_titles = 0
    if dedupe_title and (title or "").strip():
        root.children, duplicate_titles = _strip_duplicate_title_nodes(
            root.children, title, allow_text=True
        )
    body = renderer.blocks(root.children)
    wrapped = '<section style="%s"%s>%s</section>' % (
        renderer.slots["container"], renderer._target_attr("container"), body)
    wrapped = _apply_signature_style(
        wrapped, renderer.slots, editor_targets=renderer.editor_targets,
        decorations=renderer.decorations,
    )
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
        "duplicate_title_removed": duplicate_titles,
        "strip_markers": bool(strip_markers),
        "info_mode": renderer.info_mode,
        "empty": not body.strip(),
        "blocks": renderer.block_records,
        "style_catalog": catalog,
        "components": renderer.components,
        "decorations": renderer.decorations,
        "manual_style_count": renderer.manual_style_count,
        "hidden_block_count": sum(
            1 for block in renderer.block_records if not block["included"]
        ),
    }


def render_preview(
    title: str,
    content: str,
    preset: str = DEFAULT_PRESET,
    *,
    tokens: dict | None = None,
    markers: dict | None = None,
    elements: dict | None = None,
    base_styles: dict | None = None,
    components: dict | None = None,
    decorations: dict | None = None,
    strip_markers: bool = True,
    info_mode: str = INFO_SPEAKER,
    dedupe_title: bool = True,
    exclude_roles=None,
    block_styles: dict | None = None,
    exclude_blocks=None,
    label: str | None = None,
    editor_targets: bool = False,
) -> dict:
    """渲染含标题的整篇预览；主题页与扩展 API 共用同一路径。"""
    render = render_article(
        title, content, preset, tokens=tokens, markers=markers, elements=elements,
        base_styles=base_styles, components=components, decorations=decorations,
        strip_markers=strip_markers, info_mode=info_mode, dedupe_title=dedupe_title,
        exclude_roles=exclude_roles, block_styles=block_styles,
        exclude_blocks=exclude_blocks, label=label, editor_targets=editor_targets,
    )
    styles = compile_theme(
        render["preset"], tokens, elements,
        base_styles=base_styles, components=components,
    )
    safe_title = html.escape(title or "", quote=False)
    title_attr = ' data-ws-target="title"' if editor_targets else ""
    heading = (
        '<h1 style="%s"%s>%s</h1>' % (styles["title"], title_attr, safe_title)
        if (title or "").strip() else ""
    )
    title_deco = ""
    if (title or "").strip():
        title_deco = _render_title_decorations(render.get("decorations"), styles)
    body_html = render["html"]
    return {
        **render,
        "html": title_deco + heading + body_html,
        "title_html": heading,
        "body_html": body_html,
        "decorations": render.get("decorations") or default_decorations(),
        "editor_targets": bool(editor_targets),
    }


def _render_title_decorations(decorations: dict | None, styles: dict[str, str]) -> str:
    """标题周边装饰：只输出受控内联样式和转义文字。"""
    dec = (decorations or {}).get("title") or {}
    asset = dec.get("asset") or "none"
    if asset == "none":
        return ""
    accent = dec.get("color") or _slot_effective(styles, "a", "color") or "#1d5caf"
    parts: list[str] = []
    if asset in ("rule", "rule_tag"):
        parts.append(
            '<section style="margin:0 auto 14px;width:48px;'
            'border-top:3px solid %s;"></section>' % accent
        )
    if asset in ("tag", "rule_tag"):
        label = dec.get("label") or DECORATION_SPECS["title"]["default_label"]
        parts.append(
            '<p style="margin:0 0 12px;text-align:center;">'
            '<span style="display:inline-block;padding:2px 10px;border-radius:3px;'
            'background-color:%s;color:#ffffff;font-size:12px;line-height:1.5;'
            'font-weight:600;letter-spacing:2px;">%s</span></p>'
            % (accent, html.escape(label, quote=False))
        )
    return "".join(parts)
