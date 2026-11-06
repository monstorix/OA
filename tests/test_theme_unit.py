"""theme 组迁入（纯逻辑部分）：配色目录与令牌替换。"""

from __future__ import annotations

import pytest

from core import themes

pytestmark = pytest.mark.unit


def test_theme_catalog_and_tokens():
    assert len(themes.KEYS) == 5, themes.KEYS
    assert "blue" in themes.KEYS and "ink" in themes.KEYS
    style = themes.token_style("ink")
    assert "%(" not in style, "令牌替换失败：%s" % style[:120]
    assert "--app-navbar-gradient" in style and "linear-gradient" in style
    assert "--app-nav-fg" in style, "主栏文字色令牌缺失"
    assert themes.token_style("不存在") == themes.token_style(themes.DEFAULT)
