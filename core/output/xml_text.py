"""XML 1.0 文本收敛：python-docx / lxml / openpyxl 写单元格的硬限制。

旧库个别稿件的标题、正文、标签里残留 NUL、C0 控制字符或孤立代理项。
lxml 在 ``run.text = ...`` 时遇到这些字符会直接抛
``ValueError: All strings must be XML compatible``，让整份单据 500；
openpyxl 同样会拒绝控制字符。

输出层在写入前统一收敛到 XML 允许的字符集：保留制表/换行/回车，
其余不可打印字符替换为空格（避免相邻文字粘连）。
"""

from __future__ import annotations

import re

# XML 1.0 合法字符：\t \n \r、#x20-#xD7FF、#xE000-#xFFFD、#x10000+。
# 这里拦掉 C0（除 \t\n\r）、DEL、孤立代理项与 U+FFFE/U+FFFF。
_INVALID_XML = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]"
)


def xml_text(value) -> str:
    """把任意值收敛为可写入 XML 的字符串。"""
    return _INVALID_XML.sub(" ", str(value or ""))
