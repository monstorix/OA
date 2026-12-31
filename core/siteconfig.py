"""站点设置（`site_settings` 键值表）。

站点名、稿件总分、Logo、主题、登录背景统一存数据库，不再读写
`config/site.yaml`。读取带 60s 进程内缓存（与 `tagconfig` 一致），
保存后立即失效；多 worker 下其他进程最迟 60s 生效。

Logo / 背景图片文件仍写 `media/site/`，表里只存 URL。

迁移口径：旧 YAML 由 `manage.py siteconfig_import` 一次性导入，之后
`config/site.yaml` 不再参与运行。
"""

from __future__ import annotations

import logging
import os
import re
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, transaction

from core.models import SiteSetting

DEFAULT_SITE_NAME = "融媒体稿件系统"
DEFAULT_SCORE_TOTAL = 8

# 调用方沿用短键（name/score_total/logo/theme/login_bg），落库时统一加前缀，
# 避免与 tag_platform_* / tpl_default_* / rbac_* 等既有键混淆。
KEY_MAP = {
    "name": "site_name",
    "score_total": "site_score_total",
    "logo": "site_logo",
    "theme": "site_theme",
    "login_bg": "site_login_bg",
}

# 与 SiteSetting.setting_value 的 max_length 保持一致
MAX_VALUE_LENGTH = 255

_CACHE_KEY = "siteconfig:settings"
_TTL = 60

# 登录页预设背景（不依赖图片文件；没有上传背景时用默认那套）
PRESET_BACKGROUNDS: dict[str, tuple[str, str]] = {
    "blue": ("墨蓝", "#243b53"),
    "azure": ("深天蓝", "#1d5caf"),
    "sky": ("晨雾蓝", "#edf2f7"),
    "ink": ("墨色", "#1f2937"),
    "pine": ("松青", "#234e43"),
    "lilac": ("藕荷", "#f2eef6"),
    "warm": ("暖阳", "#f3ebe0"),
    "paper": ("新闻纸", "#f4f3ef"),
}
DEFAULT_PRESET = "blue"
# 深色登录背景：品牌文字需要反白（墨蓝/墨色；图片背景统一按偏暗处理）
from core.themes import DARK_NAV as _DARK_NAV  # noqa: E402


def bust_site_cache() -> None:
    """保存站点设置后调用；立即失效缓存。"""
    cache.delete(_CACHE_KEY)


def _load() -> dict[str, str]:
    """读取 5 个站点键。

    返回的 dict 只包含**实际存在的键**：空字符串值也是合法值（例如清除 Logo），
    因此不能用「值是否为空」判断是否回退到默认值。
    """
    cached = cache.get(_CACHE_KEY)
    if cached is not None:
        return dict(cached)

    try:
        rows = SiteSetting.objects.filter(
            setting_key__in=list(KEY_MAP.values())
        ).values_list("setting_key", "setting_value")
        data = {key: (value or "") for key, value in rows}
    except DatabaseError as exc:
        # 尚未 migrate 或数据库不可用：按默认值继续，避免站点设置阻断启动。
        # 但必须留日志且不缓存失败结果——否则「表在别的 schema / 连错库」
        # 会表现成「重启后站点名回退默认」且毫无线索。
        from core import dbmeta

        logging.getLogger("oa.siteconfig").warning(
            "读取 site_settings 失败（%s）：%s", dbmeta.describe(), exc
        )
        return {}

    cache.set(_CACHE_KEY, dict(data), _TTL)
    return data


def _value(short_key: str) -> str | None:
    """键不存在返回 None；存在但为空返回空串。"""
    return _load().get(KEY_MAP[short_key])


def site_name() -> str:
    value = (_value("name") or "").strip()
    return value or DEFAULT_SITE_NAME


def score_total() -> int:
    raw = (_value("score_total") or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_SCORE_TOTAL
    return value if 1 <= value <= 100 else DEFAULT_SCORE_TOTAL


def site_logo() -> str:
    """自定义 Logo 地址（未设置返回空，模板回退到内置图标）。"""
    return (_value("logo") or "").strip()


def site_theme() -> str:
    """全站默认配色主题（空表示天蓝）。"""
    return (_value("theme") or "").strip()


def login_bg_value() -> str:
    """登录背景的原始配置：`preset:<名>` / `/media/...` / 空。"""
    return (_value("login_bg") or "").strip()


def _bg_css(value: str) -> str:
    if value.startswith("preset:"):
        name = value.split(":", 1)[1].strip()
        return PRESET_BACKGROUNDS.get(name, PRESET_BACKGROUNDS[DEFAULT_PRESET])[1]
    if value.startswith(("/media/", "http://", "https://")):
        safe = value.replace("'", "%27").replace(")", "%29")
        return "url('%s') center / cover no-repeat" % safe
    return PRESET_BACKGROUNDS[DEFAULT_PRESET][1]


def login_bg_css() -> str:
    """登录页背景的 CSS 值（渐变或图片），总能返回一个可用值。"""
    return _bg_css(login_bg_value())


def login_bg_css_dark() -> str:
    """暗色模式下的登录背景：预设色改用对应主题的深色导航底，图片保持原样。"""
    from core.themes import DEFAULT, THEMES

    value = login_bg_value()
    if value.startswith("preset:"):
        name = value.split(":", 1)[1].strip()
        return THEMES.get(name, THEMES[DEFAULT])["dark"]["gradient"]
    if value.startswith(("/media/", "http://", "https://")):
        return _bg_css(value)
    return THEMES[DEFAULT]["dark"]["gradient"]


def _bg_kind(value: str) -> tuple[str, str]:
    if value.startswith("preset:"):
        return "preset", value.split(":", 1)[1].strip()
    if value.startswith(("/media/", "http://", "https://")):
        return "image", value
    return "", ""


def login_bg_kind() -> tuple[str, str]:
    """给设置页区分展示：('preset', 名) / ('image', 地址) / ('', '')。"""
    return _bg_kind(login_bg_value())


def _bg_dark(value: str) -> bool:
    kind, detail = _bg_kind(value)
    if kind == "preset":
        return detail in _DARK_NAV
    return kind == "image"


def login_bg_dark() -> bool:
    """登录背景是否为深色（决定品牌文字用白字还是深色字）。

    图片背景无法判断明暗，统一按「可能偏暗」处理。
    """
    return _bg_dark(login_bg_value())


def set_site_values(values: dict[str, str]) -> None:
    """写入站点设置（键名为短键，见 `KEY_MAP`）。

    空字符串是合法值（清空 Logo / 背景），照常落库；读取时按「键是否存在」
    而不是「值是否为空」决定是否回退默认值。
    """
    unknown = sorted(set(values) - set(KEY_MAP))
    if unknown:
        raise ValueError("未知站点设置键：%s" % ",".join(unknown))

    rows: list[tuple[str, str]] = []
    for short_key, value in values.items():
        text = str(value)
        if len(text) > MAX_VALUE_LENGTH:
            raise ValueError("站点设置值过长（上限 %d 字符）" % MAX_VALUE_LENGTH)
        rows.append((KEY_MAP[short_key], text))

    with transaction.atomic():
        for setting_key, text in rows:
            SiteSetting.objects.update_or_create(
                setting_key=setting_key, defaults={"setting_value": text}
            )
    bust_site_cache()
    # 平台名/配色也在 site_settings 里，保存后让它的缓存立即失效
    from core.tagconfig import bust_platform_cache

    bust_platform_cache()


# ---------------------------------------------------------------- 品牌图片
MAX_BRAND_BYTES = 2 * 1024 * 1024
MAX_SVG_BYTES = 512 * 1024

_SVG_NS = "http://www.w3.org/2000/svg"
_XML_NS = "http://www.w3.org/XML/1998/namespace"

# SVG 白名单：只保留绘图/渐变/文字所需元素；脚本、动画、外链、foreignObject 等一律剔除。
_SVG_TAGS = frozenset({
    "svg", "g", "defs", "title", "desc", "clipPath",
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "linearGradient", "radialGradient", "stop", "text", "tspan",
})
_SVG_ATTRS = frozenset({
    "id", "class", "style", "transform", "viewBox", "preserveAspectRatio",
    "version", "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width",
    "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "stroke-dashoffset",
    "stroke-opacity", "stroke-miterlimit", "opacity", "color", "display",
    "visibility", "clip-path", "clip-rule",
    "d", "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2",
    "width", "height", "points",
    "offset", "stop-color", "stop-opacity", "gradientUnits",
    "gradientTransform", "spreadMethod", "fx", "fy", "fr",
    "font-family", "font-size", "font-weight", "font-style", "text-anchor",
    "dominant-baseline", "letter-spacing", "word-spacing", "text-decoration",
    "dx", "dy", "rotate", "space",
})
_SVG_BAD_MARKUP = ("<!doctype", "<!entity", "<!element", "<!attlist", "<?xml-stylesheet")
_SVG_SCHEME_RE = re.compile(r"(?:javascript:|vbscript:|data:)", re.I)
_SVG_URL_RE = re.compile(r"url\(([^)]*)\)", re.I)
_SVG_WS_RE = re.compile(r"[\s\x00-\x1f]+")


def _image_suffix(head: bytes) -> str:
    """按文件头判类型，不信扩展名。"""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return ""


def _raster_problem(data: bytes, suffix: str) -> str:
    """位图结构/尺寸基础校验，避免只凭 8 字节魔数接收任意载荷。"""
    if suffix == ".png":
        if len(data) < 33 or data[12:16] != b"IHDR" or b"IDAT" not in data:
            return "PNG 文件损坏或结构不完整"
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        if not (0 < width <= 20000 and 0 < height <= 20000):
            return "PNG 图片尺寸异常"
        return ""
    if suffix == ".jpg":
        if len(data) < 4 or not data.startswith(b"\xff\xd8\xff"):
            return "JPG 文件损坏"
        i = 2
        dims = None
        while i + 4 <= len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            while i < len(data) and data[i] == 0xFF:
                i += 1
            if i >= len(data):
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                continue
            if i + 2 > len(data):
                return "JPG 文件损坏"
            seglen = int.from_bytes(data[i:i + 2], "big")
            if seglen < 2 or i + seglen > len(data):
                return "JPG 文件损坏"
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF) and seglen >= 7:
                height = int.from_bytes(data[i + 3:i + 5], "big")
                width = int.from_bytes(data[i + 5:i + 7], "big")
                if not (0 < width <= 20000 and 0 < height <= 20000):
                    return "JPG 图片尺寸异常"
                dims = (width, height)
                break
            i += seglen
        if dims is None:
            return "JPG 文件缺少尺寸信息"
        return ""
    if suffix == ".webp":
        if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            return "WEBP 文件损坏"
        declared = int.from_bytes(data[4:8], "little") + 8
        if declared > len(data) or data[12:16] not in (b"VP8 ", b"VP8L", b"VP8X"):
            return "WEBP 文件损坏"
        return ""
    return "不支持的图片格式"


def _looks_svg(head: bytes) -> bool:
    text = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return text.startswith(b"<svg") or text.startswith(b"<?xml")


def _svg_attr_safe(name: str, value: str) -> bool:
    compact = _SVG_WS_RE.sub("", value).lower()
    if name.startswith("on") or name in ("href", "src", "xlink:href"):
        return False
    if _SVG_SCHEME_RE.search(compact) or "expression(" in compact or "@import" in compact:
        return False
    for match in _SVG_URL_RE.finditer(compact):
        target = match.group(1).strip("'\"")
        if not target.startswith("#"):
            return False
    return True


def _clean_svg_node(elem, depth: int = 0):
    if not isinstance(elem.tag, str):
        raise ValueError("bad tag")
    tag = elem.tag
    if tag.startswith("{"):
        ns, local = tag[1:].split("}", 1)
        if ns != _SVG_NS:
            raise ValueError("bad namespace")
    else:
        local = tag
    if local not in _SVG_TAGS:
        raise ValueError("bad element")
    new = ET.Element("{%s}%s" % (_SVG_NS, local))
    for key, value in elem.attrib.items():
        if key.startswith("{"):
            ns, attr_name = key[1:].split("}", 1)
            if ns != _XML_NS:
                raise ValueError("bad attribute namespace")
            full_name = "{%s}%s" % (ns, attr_name)
        else:
            attr_name = key
            full_name = key
        if attr_name == "xmlns" or attr_name.startswith("xmlns:"):
            continue
        if attr_name not in _SVG_ATTRS or not isinstance(value, str):
            raise ValueError("bad attribute")
        if not _svg_attr_safe(attr_name, value):
            raise ValueError("unsafe attribute")
        new.set(full_name, value)
    new.text = elem.text if isinstance(elem.text, str) else None
    for child in elem:
        if depth >= 64:
            raise ValueError("too deep")
        new_child = _clean_svg_node(child, depth + 1)
        new_child.tail = child.tail if isinstance(child.tail, str) else None
        new.append(new_child)
    return new


def _sanitize_svg(data: bytes) -> tuple[bytes, str]:
    """校验并按白名单重建 SVG；返回 (安全内容, 错误描述)。"""
    if len(data) > MAX_SVG_BYTES:
        return b"", "SVG 不能超过 512KB"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return b"", "SVG 需存为 UTF-8 文本"
    low = text.lower()
    if any(token in low for token in _SVG_BAD_MARKUP):
        return b"", "SVG 含不允许的内容（脚本/事件/外链）"
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return b"", "不是有效的 SVG"
    root_name = root.tag.split("}")[-1] if isinstance(root.tag, str) else ""
    if root_name != "svg":
        return b"", "不是有效的 SVG"
    try:
        safe_root = _clean_svg_node(root)
    except (ValueError, RecursionError):
        return b"", "SVG 含不允许的内容（脚本/事件/外链）"
    ET.register_namespace("", _SVG_NS)
    try:
        cleaned = ET.tostring(safe_root, encoding="utf-8", xml_declaration=False)
    except (ValueError, RecursionError):
        return b"", "SVG 含不允许的内容（脚本/事件/外链）"
    if len(cleaned) > MAX_SVG_BYTES:
        return b"", "SVG 不能超过 512KB"
    return cleaned, ""


def _svg_problem(data: bytes) -> str:
    """返回 SVG 的问题描述；空串表示可用。"""
    return _sanitize_svg(data)[1]


def save_brand_image(uploaded, prefix: str, allow_svg: bool = False) -> tuple[str, str]:
    """保存上传图片，返回 (url, 错误)。

    - 位图只收 PNG / JPG / WEBP，≤ 2MB；
    - `allow_svg=True`（目前只给 Logo）时额外收 SVG：≤512KB、UTF-8、无脚本/事件/外链；
    - Logo 用 SVG 在缩放时不失真，是设计首选。
    """
    if uploaded is None or not getattr(uploaded, "size", 0):
        return "", "没有选择文件"
    if uploaded.size > MAX_BRAND_BYTES:
        return "", "图片不能超过 2MB"
    head = uploaded.read(1024) or b""
    uploaded.seek(0)

    suffix = _image_suffix(head)
    if not suffix and allow_svg and _looks_svg(head):
        data = uploaded.read(MAX_SVG_BYTES + 1)
        uploaded.seek(0)
        svg_bytes, problem = _sanitize_svg(data)
        if problem:
            return "", problem
        suffix = ".svg"
        payload = svg_bytes
    elif not suffix:
        return "", "只支持 PNG / JPG / WEBP 图片" if not allow_svg else "只支持 PNG / JPG / WEBP / SVG 图片"
    else:
        payload = uploaded.read(MAX_BRAND_BYTES + 1)
        uploaded.seek(0)
        if len(payload) > MAX_BRAND_BYTES:
            return "", "图片不能超过 2MB"
        problem = _raster_problem(payload, suffix)
        if problem:
            return "", problem

    folder = Path(settings.MEDIA_ROOT) / "site"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d%H%M%S")
    name = "%s-%s-%s%s" % (prefix, stamp, uuid.uuid4().hex[:8], suffix)
    path = folder / name
    tmp_path = folder / (name + ".tmp")
    try:
        tmp_path.write_bytes(payload)
        os.replace(tmp_path, path)
    except OSError:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        return "", "图片保存失败，请稍后重试"
    return (settings.MEDIA_URL.rstrip("/") + "/site/" + path.name), ""


def drop_brand_image(url: str) -> None:
    """删除站点目录下旧的品牌图片（仅限 /media/site/，防误删）。"""
    if not url or not url.startswith(settings.MEDIA_URL.rstrip("/") + "/site/"):
        return
    name = url.rsplit("/", 1)[-1]
    path = Path(settings.MEDIA_ROOT) / "site" / name
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass
