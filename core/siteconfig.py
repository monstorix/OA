"""读取站点配置（`config/site.yaml`）。

兼容旧站 ASP 注释壳（行首 `' ` 前缀）与纯 YAML 两种写法：旧文件继续可读，
新文件按纯 YAML 生成。按文件 mtime 缓存，站点信息改动即时生效。

`site` 段目前包含：`name`（站点名）、`score_total`（稿件总分）、
`logo`（Logo 地址，可为空）、`login_bg`（`preset:<名>` 或图片地址）。
"""

from __future__ import annotations

import os
import re
import tempfile
import time
from pathlib import Path

from django.conf import settings

_CACHE: dict = {}

# 登录页预设背景（不依赖图片文件；没有上传背景时用默认那套）
PRESET_BACKGROUNDS: dict[str, tuple[str, str]] = {
    "blue": ("天蓝", "linear-gradient(155deg, #1a5fb4 0%, #3584e4 60%, #62a0ea 100%)"),
    "sky": ("晨雾蓝", "linear-gradient(155deg,#eef6ff 0%,#d7e9ff 48%,#bcd8f7 100%)"),
    "ink": ("墨色", "linear-gradient(155deg,#243449 0%,#141c2b 60%,#0b1020 100%)"),
    "warm": ("暖阳", "linear-gradient(155deg,#fff8ef 0%,#ffe9cf 55%,#ffd9ae 100%)"),
    "paper": ("新闻纸", "linear-gradient(155deg,#f8f8f6 0%,#ecebe5 100%)"),
}
DEFAULT_PRESET = "blue"
# 深色登录背景：品牌文字需要反白（天蓝/墨色；图片背景统一按偏暗处理）
from core.themes import DARK_NAV as _DARK_NAV  # noqa: E402


def _sections() -> dict:
    path = settings.SITE_CONFIG
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _CACHE.get("mtime") == mtime:
        return _CACHE.get("data", {})

    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return {}

    bodies: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "<%", "%>")):
            continue
        if stripped.startswith("'"):
            body = stripped[1:]                 # 去掉旧 ASP 注释引号
            if body.startswith(" "):
                body = body[1:]                 # 再去掉一个分隔空格，保留相对缩进
        else:
            body = line.rstrip()                # 纯 YAML 行
        if body.strip() and not body.lstrip().startswith("#"):
            bodies.append(body)

    data: dict[str, dict[str, str]] = {}
    current: str | None = None
    for body in bodies:
        if not body.strip() or body.lstrip().startswith("#"):
            continue
        indent = len(body) - len(body.lstrip(" "))
        line = body.strip()
        if indent == 0 and line.endswith(":"):
            current = line[:-1].strip()
            data[current] = {}
        elif current and ":" in line:
            key, value = line.split(":", 1)
            data[current][key.strip()] = value.strip()

    _CACHE["mtime"] = mtime
    _CACHE["data"] = data
    return data


def site_name() -> str:
    return _sections().get("site", {}).get("name") or "融媒体稿件系统"


def score_total() -> int:
    try:
        return int(_sections().get("site", {}).get("score_total") or 8)
    except ValueError:
        return 8


def site_logo() -> str:
    """自定义 Logo 地址（未设置返回空，模板回退到内置图标）。"""
    return (_sections().get("site", {}).get("logo") or "").strip()


def site_theme() -> str:
    """全站默认配色主题（`site.theme`，空表示天蓝）。"""
    return (_sections().get("site", {}).get("theme") or "").strip()


def login_bg_value() -> str:
    """登录背景的原始配置：`preset:<名>` / `/media/...` / 空。"""
    return (_sections().get("site", {}).get("login_bg") or "").strip()


def login_bg_css() -> str:
    """登录页背景的 CSS 值（渐变或图片），总能返回一个可用值。"""
    value = login_bg_value()
    if value.startswith("preset:"):
        name = value.split(":", 1)[1].strip()
        return PRESET_BACKGROUNDS.get(name, PRESET_BACKGROUNDS[DEFAULT_PRESET])[1]
    if value.startswith(("/media/", "http://", "https://")):
        safe = value.replace("'", "%27").replace(")", "%29")
        return "url('%s') center / cover no-repeat" % safe
    return PRESET_BACKGROUNDS[DEFAULT_PRESET][1]


def login_bg_kind() -> tuple[str, str]:
    """给设置页区分展示：('preset', 名) / ('image', 地址) / ('', '')。"""
    value = login_bg_value()
    if value.startswith("preset:"):
        return "preset", value.split(":", 1)[1].strip()
    if value.startswith(("/media/", "http://", "https://")):
        return "image", value
    return "", ""


def login_bg_dark() -> bool:
    """登录背景是否为深色（决定品牌文字用白字还是深色字）。

    图片背景无法判断明暗，统一按“可能偏暗”处理。
    """
    kind, value = login_bg_kind()
    if kind == "preset":
        return value in _DARK_NAV
    return kind == "image"


# 独立部署（无配置文件）时的初始模板：纯 YAML，不再带旧站 ASP 注释壳。
INIT_TEMPLATE = (
    "# OA 站点配置（修改后即时生效；本文件不入库）\n"
    "site:\n"
    "   name: 融媒体稿件系统\n"
    "   score_total: 8\n"
)


def set_site_values(values: dict[str, str]) -> None:
    """行级更新站点 YAML 的 `site` 段，保留其余内容（含旧站注释壳）。

    文件不存在时（独立部署首次保存）按初始模板自举，生成 `config/site.yaml`。
    """
    path = settings.SITE_CONFIG
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raw = INIT_TEMPLATE
        path.parent.mkdir(parents=True, exist_ok=True)
    lines = raw.splitlines()
    out: list[str] = []
    section = ""
    site_header = -1
    last_site_key = -1
    seen = {key: False for key in values}
    for line in lines:
        match = re.match(r"^(' ?)?(.*)$", line)
        if match is None:
            out.append(line)
            continue
        quote_prefix, body = match.groups()
        quote_prefix = quote_prefix or ""
        stripped = body.strip()
        if not stripped or stripped.startswith("#"):
            out.append(line)
            continue
        indent = len(body) - len(body.lstrip(" "))
        if indent == 0 and stripped.endswith(":"):
            section = stripped[:-1].strip()
            if section == "site":
                site_header = len(out)
            out.append(line)
            continue
        if section == "site" and ":" in stripped:
            key = stripped.split(":", 1)[0].strip()
            if key in values:
                out.append(quote_prefix + body[:indent] + key + ": " + values[key])
                seen[key] = True
                last_site_key = len(out) - 1
                continue
            last_site_key = len(out)
        out.append(line)

    inserts = [(key, value) for key, value in values.items() if not seen[key]]
    if inserts:
        position = last_site_key + 1 if last_site_key >= 0 else site_header + 1
        for offset, (key, value) in enumerate(inserts):
            out.insert(position + offset, "   %s: %s" % (key, value))

    # 备份名跟随原文件名（site.yaml → site.yaml.bak）
    backup = path.with_name(path.name + ".bak")
    backup.write_text(raw, encoding="utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix="site_yaml_", dir=str(path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text("\n".join(out) + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    _CACHE.clear()
    # 平台名/配色也在 site_settings 里，保存后让它的缓存立即失效
    from core.tagconfig import bust_platform_cache

    bust_platform_cache()


def update_site_values(name: str, score: int) -> None:
    """兼容旧调用：只改站点名与总分。"""
    set_site_values({"name": str(name), "score_total": str(score)})


# ---------------------------------------------------------------- 品牌图片
MAX_BRAND_BYTES = 2 * 1024 * 1024
MAX_SVG_BYTES = 512 * 1024

# SVG 里不允许出现的东西：脚本、事件钩子、外部引用（防 XSS / 防内网探测）
_SVG_FORBIDDEN = (
    "<script", "<foreignobject", "<iframe", "<embed", "<object",
    "javascript:", "onload=", "onerror=", "onclick=", "onmouseover=",
    'xlink:href="http', "xlink:href='http", 'href="http', "href='http",
)


def _image_suffix(head: bytes) -> str:
    """按文件头判类型，不信扩展名。"""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return ""


def _looks_svg(head: bytes) -> bool:
    text = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return text.startswith(b"<svg") or text.startswith(b"<?xml")


def _svg_problem(data: bytes) -> str:
    """返回 SVG 的问题描述；空串表示可用。"""
    if len(data) > MAX_SVG_BYTES:
        return "SVG 不能超过 512KB"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "SVG 需存为 UTF-8 文本"
    low = text.lower()
    if "<svg" not in low:
        return "不是有效的 SVG"
    for token in _SVG_FORBIDDEN:
        if token in low:
            return "SVG 含不允许的内容（脚本/事件/外链）"
    return ""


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
        problem = _svg_problem(data)
        if problem:
            return "", problem
        suffix = ".svg"
    if not suffix:
        return "", "只支持 PNG / JPG / WEBP 图片" if not allow_svg else "只支持 PNG / JPG / WEBP / SVG 图片"

    folder = Path(settings.MEDIA_ROOT) / "site"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d%H%M%S")
    path = folder / ("%s-%s%s" % (prefix, stamp, suffix))
    with path.open("wb") as fh:
        if suffix == ".svg":
            fh.write(data)
        else:
            for chunk in uploaded.chunks():
                fh.write(chunk)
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
