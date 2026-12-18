"""标签与平台配置的共享口径（稿件域 / 标签管理域共用）。

平台配置已迁入 ``core.platforms``；这里保留色板与配色校验。
"""

from __future__ import annotations

import re

# 管理页色板：名称用于下拉展示，值写入 tags.color / platforms.color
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


def bust_platform_cache() -> None:
    """保留旧调用点；平台快照按请求实时读取，无需清理。"""
    return None



