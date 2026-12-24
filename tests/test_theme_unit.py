"""theme 组迁入（纯逻辑部分）：配色目录与令牌替换。"""

from __future__ import annotations

import pytest

from core import themes

pytestmark = pytest.mark.unit


def test_theme_catalog_and_tokens():
    assert len(themes.KEYS) == 8, themes.KEYS
    assert {"blue", "azure", "sky", "ink", "pine", "lilac", "warm", "paper"} <= set(themes.KEYS)
    assert themes.THEMES["azure"]["label"] == "深天蓝"
    assert themes.THEMES["azure"]["primary"] == "#1d5caf", "应保留修改为墨蓝前的深天蓝主色"
    assert themes.DARK_NAV == frozenset({"blue", "azure", "ink", "pine"})
    style = themes.token_style("ink")
    assert "%(" not in style, "令牌替换失败：%s" % style[:120]
    assert "--app-navbar-gradient" in style
    assert "linear-gradient" not in style, "导航应使用克制的纯色底色"
    assert themes.theme(themes.DEFAULT)["gradient"].startswith("#")
    assert "--app-nav-fg" in style, "主栏文字色令牌缺失"
    assert themes.token_style("不存在") == themes.token_style(themes.DEFAULT)


def _contrast(fg: str, bg: str) -> float:
    def lum(value: str) -> float:
        value = value.lstrip("#")
        if len(value) == 3:
            value = "".join(ch * 2 for ch in value)
        rgb = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        rgb = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    a, b = lum(fg), lum(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def test_theme_dark_tokens_are_complete_and_accessible():
    required = {
        "gradient", "nav_fg", "nav_hover", "nav_active", "nav_badge",
        "nav_badge_border", "nav_outline_border", "nav_outline_border_hover",
        "nav_outline_hover", "nav_border", "primary", "fg", "emphasis",
        "subtle", "muted", "border", "ring", "contrast",
    }
    for key, spec in themes.THEMES.items():
        # 浅色主色/导航/浅底文字同样满足 AA，避免新增主题只照顾暗色
        assert _contrast(spec["contrast"], spec["primary"]) >= 4.5, \
            "%s 浅色实心底对比度不足" % key
        assert _contrast(spec["fg"], spec["subtle"]) >= 4.5, \
            "%s 浅色浅底文字对比度不足" % key
        assert _contrast(spec["nav_fg"], spec["gradient"]) >= 4.5, \
            "%s 浅色导航文字对比度不足" % key
        dark = spec.get("dark") or {}
        assert required <= set(dark), "%s 暗色令牌不完整：%s" % (key, required - set(dark))
        assert _contrast(dark["contrast"], dark["primary"]) >= 4.5, \
            "%s 暗色实心底对比度不足" % key
        assert _contrast(dark["fg"], dark["subtle"]) >= 4.5, \
            "%s 暗色浅底文字对比度不足" % key
        assert _contrast(dark["nav_fg"], dark["gradient"]) >= 4.5, \
            "%s 暗色导航文字对比度不足" % key
        style = themes.token_style(key)
        assert "light-dark(%s, %s)" % (spec["primary"], dark["primary"]) in style


def test_theme_dark_navigation_is_never_light():
    for key, spec in themes.THEMES.items():
        dark = spec["dark"]["gradient"]
        assert _contrast("#fff", dark) > 4.5 or dark.startswith("#")
        # 相对亮度应明显偏低，保证深色模式下主栏不会仍是浅色
        value = dark.lstrip("#")
        rgb = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        assert 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2] < 0.25, key
