"""旧版网页版式渲染：串联单表格/正文、纯文本与审播单分页。

本模块只做结构与转义，不查库、不依赖业务模型；业务适配器负责取数，
再把列定义、条目、签字行等传入。
"""

from __future__ import annotations

import re
from html import escape

DEFAULT_TXT_HEAD = "{sitename}{colname}（{date}），时长{duration}，节目单如下。"
DEFAULT_TXT_ITEM = "{seq}. {title}"

TOKEN_RE = re.compile(r"\{[a-z]+\}")


def fill_tokens(pattern: str, values: dict[str, str]) -> str:
    """一次性替换模板令牌：不把替换结果再交给后续令牌（避免二次解析）。"""
    return TOKEN_RE.sub(
        lambda match: values.get(match.group(0), match.group(0)), pattern or "")


def rundown_print_rows(columns: list[str], rows: list[dict],
                       full_col: str, blank_rows: int) -> tuple[list[dict], list[dict]]:
    """屏幕打印行与空白补记行；序号与整单栏目继承规则与模板一致。"""
    print_rows = []
    for seq, row in enumerate(rows, start=1):
        cells = []
        for key in columns:
            if key == "seq":
                cells.append(str(seq))
            elif key == "colname":
                cells.append(row["colname"] or full_col)
            else:
                cells.append(row[key])
        print_rows.append({"theme": "", "cells": cells})

    blank_cells = []
    for index in range(max(0, blank_rows)):
        cells = []
        for key in columns:
            cells.append(str(len(rows) + index + 1) if key == "seq" else "")
        blank_cells.append({"theme": "blank", "cells": cells})
    return print_rows, blank_cells


def rundown_table_html(*, columns: list[str], labels: dict[str, str],
                       rows: list[dict], full_col: str, blank_rows: int,
                       sign_lines: list[str], sign_style: int) -> str:
    """串联单表格：表头、条目、空白行、签字行与空态。"""
    head_cells = "".join(f"<th>{escape(labels[key])}</th>" for key in columns)
    body_cells = []
    for seq, row in enumerate(rows, start=1):
        cells = []
        for key in columns:
            if key == "seq":
                cells.append(f'<td class="rd-c-seq">{seq}</td>')
                continue
            value = (row["colname"] or full_col) if key == "colname" else row[key]
            cls = ' class="rd-c-title"' if key == "title" else ""
            cells.append(f"<td{cls}>{escape(value or '')}</td>")
        body_cells.append(f'<tr class="rd-it-tr">{"".join(cells)}</tr>')

    for offset in range(max(0, blank_rows)):
        cells = []
        for key in columns:
            if key == "seq":
                cells.append(f'<td class="rd-c-seq">{len(rows) + offset + 1}</td>')
            else:
                cells.append("<td>&nbsp;</td>")
        body_cells.append(f"<tr>{''.join(cells)}</tr>")

    if not rows and blank_rows == 0:
        body_cells.append(
            f'<tr><td colspan="{len(columns)}" class="rd-empty">本单暂无条目</td></tr>'
        )

    inline_sign = int(sign_style or 0) == 1
    if inline_sign and sign_lines:
        if len(columns) >= 3:
            name_span = len(columns) - 2
            for name in sign_lines:
                body_cells.append(
                    f'<tr class="rd-sign-tr"><td colspan="{name_span}" class="rd-sign-name">'
                    f'{escape(name)}</td><td class="rd-sign-box">签字</td>'
                    f'<td class="rd-sign-box">日期</td></tr>'
                )
        elif columns:
            for name in sign_lines:
                body_cells.append(
                    f'<tr class="rd-sign-tr"><td colspan="{len(columns)}" class="rd-sign-name">'
                    f'{escape(name)}　签字：＿＿＿＿＿　日期：＿＿＿＿＿</td></tr>'
                )

    html = (
        f'<table class="rd-table"><thead><tr>{head_cells}</tr></thead>'
        f'<tbody>{"".join(body_cells)}</tbody></table>'
    )
    if sign_lines and not inline_sign:
        html += (
            '<div class="rd-sign">'
            + "".join(
                f'<span class="rd-sign-item">{escape(name)}：'
                f'<span class="rd-sign-line"></span></span>'
                for name in sign_lines
            )
            + "</div>"
        )
    return html


def rundown_document_html(*, head: str, subline: str, columns: list[str],
                          labels: dict[str, str], rows: list[dict],
                          full_col: str, blank_rows: int,
                          sign_lines: list[str], sign_style: int) -> str:
    """串联单导出用 HTML 正文（标题 + 副标题 + 表格）。"""
    return (
        f'<h1 class="rd-head">{escape(head)}</h1>'
        f'<p class="rd-subline">{escape(subline)}</p>'
        + rundown_table_html(
            columns=columns, labels=labels, rows=rows, full_col=full_col,
            blank_rows=blank_rows, sign_lines=sign_lines, sign_style=sign_style)
    )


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


def paginate_pairs(payloads: list[dict], per_page: int = 2) -> list[dict]:
    """A5 对切分页：每页放 a/b 两篇；不足一页时 b 为 None。"""
    pages = []
    step = max(1, per_page)
    for index in range(0, len(payloads), step):
        page = {"a": payloads[index]}
        page["b"] = payloads[index + 1] if index + 1 < len(payloads) else None
        pages.append(page)
    return pages
