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


def platform_cfg() -> dict[int, tuple[str, str]]:
    """读取平台标签的显示名/配色；缺失项回退默认值。"""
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
    return cfg
