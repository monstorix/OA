"""标签与平台配置的共享口径（稿件域 / 标签管理域共用）。"""

from __future__ import annotations

import re

from core.models import SiteSetting

DEFAULT_PLATFORM = {0: ("标准", "#D6EAF8"), 1: ("新媒", "#FCF3CF")}

# 管理页色板：名称用于下拉展示，值写入 tags.color / site_settings
PALETTE = [
    ("浅蓝", "#E5ECF9"),
    ("米黄", "#FCF3CF"),
    ("浅绿", "#D4EFDF"),
    ("粉红", "#FADBD8"),
    ("淡紫", "#E8DAEF"),
    ("天蓝", "#D6EAF8"),
    ("杏色", "#FDEBD0"),
    ("浅灰", "#EAECEE"),
]

_SAFE_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{1,6}$")


def tag_color(raw: str | None) -> str:
    value = (raw or "").strip()
    return value if _SAFE_COLOR_RE.match(value) else "#E5ECF9"


_PLATFORM_CACHE: dict = {"at": 0.0, "data": None}
_PLATFORM_TTL = 60.0


def bust_platform_cache() -> None:
    """站点设置保存平台名/配色后调用（否则最多 60s 才生效）。"""
    _PLATFORM_CACHE["at"] = 0.0
    _PLATFORM_CACHE["data"] = None


def platform_cfg() -> dict[int, tuple[str, str]]:
    """读取平台标签的显示名/配色；缺失项回退默认值。

    几乎不变，但**每个页面都会调用一次**：逐请求查 site_settings 在远程数据库下
    就是白白多一个往返，这里做 60s TTL（保存配置时由 bust_platform_cache 立即失效）。
    """
    import time

    now = time.time()
    if _PLATFORM_CACHE["data"] is not None and now - _PLATFORM_CACHE["at"] < _PLATFORM_TTL:
        return dict(_PLATFORM_CACHE["data"])

    cfg = dict(DEFAULT_PLATFORM)
    rows = SiteSetting.objects.filter(
        setting_key__in=[
            "tag_platform_0_name",
            "tag_platform_0_color",
            "tag_platform_1_name",
            "tag_platform_1_color",
        ]
    ).values_list("setting_key", "setting_value")
    for key, value in rows:
        text = (value or "").strip()
        if not text:
            continue
        if key == "tag_platform_0_name":
            cfg[0] = (text[:20], cfg[0][1])
        elif key == "tag_platform_0_color":
            cfg[0] = (cfg[0][0], tag_color(text))
        elif key == "tag_platform_1_name":
            cfg[1] = (text[:20], cfg[1][1])
        elif key == "tag_platform_1_color":
            cfg[1] = (cfg[1][0], tag_color(text))
    _PLATFORM_CACHE["at"], _PLATFORM_CACHE["data"] = now, dict(cfg)
    return cfg
