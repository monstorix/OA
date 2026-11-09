"""串联单纯文本合成（复制节目单）。"""

from __future__ import annotations

import pytest

from core.output.html import fill_tokens, text_document

pytestmark = pytest.mark.unit


def test_fill_tokens_is_single_pass():
    result = fill_tokens("{title} {missing}", {"{title}": "{date}", "{date}": "2026"})
    assert result == "{date} {missing}"


def test_text_document_uses_default_and_custom_patterns():
    default = text_document(
        head_pattern="", item_pattern="",
        head_values={"{sitename}": "站", "{colname}": "时政",
                     "{date}": "2026-11-09", "{duration}": "3:00", "{title}": "单"},
        item_rows=[{"{seq}": "1", "{title}": "第一条"}],
    )
    assert default.startswith("站时政（2026-11-09）")
    assert "\r\n1. 第一条" in default

    custom = text_document(
        head_pattern="{title}", item_pattern="{seq}-{title}",
        head_values={"{title}": "标题"},
        item_rows=[{"{seq}": "1", "{title}": "条目"}],
    )
    assert custom == "标题\r\n1-条目"
