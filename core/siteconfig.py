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
import time
from pathlib import Path

from django.conf import settings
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

_CACHE: dict = {"at": 0.0, "data": None}
_TTL = 60.0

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


def bust_site_cache() -> None:
    """保存站点设置后调用；本进程立即生效，其他 worker 最迟 60s。"""
    _CACHE["at"] = 0.0
    _CACHE["data"] = None


def _load() -> dict[str, str]:
    """读取 5 个站点键。

    返回的 dict 只包含**实际存在的键**：空字符串值也是合法值（例如清除 Logo），
    因此不能用「值是否为空」判断是否回退到默认值。
    """
    now = time.time()
    if _CACHE["data"] is not None and now - _CACHE["at"] < _TTL:
        return dict(_CACHE["data"])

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

    _CACHE["at"], _CACHE["data"] = now, dict(data)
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
