"""串联单纯文本合成（供“复制节目单”使用）。

本模块只做令牌替换，不查库、不依赖业务模型；业务适配器负责取数。
"""

from __future__ import annotations

import re

DEFAULT_TXT_HEAD = "{sitename}{colname}（{date}），时长{duration}，节目单如下。"
DEFAULT_TXT_ITEM = "{seq}. {title}"

TOKEN_RE = re.compile(r"\{[a-z]+\}")


def fill_tokens(pattern: str, values: dict[str, str]) -> str:
    """一次性替换模板令牌：不把替换结果再交给后续令牌（避免二次解析）。"""
    return TOKEN_RE.sub(
        lambda match: values.get(match.group(0), match.group(0)), pattern or "")


def text_document(*, head_pattern: str, item_pattern: str,
                  head_values: dict[str, str], item_rows: list[dict[str, str]],
                  default_head: str = DEFAULT_TXT_HEAD,
                  default_item: str = DEFAULT_TXT_ITEM) -> str:
    """按 txthead/txtitem 令牌合成纯文本；空模式使用内置默认。"""
    head = fill_tokens((head_pattern or "").strip() or default_head, head_values)
    parts = [head]
    for values in item_rows:
        parts.append("\r\n" + fill_tokens((item_pattern or "").strip() or default_item, values))
    return "".join(parts)
