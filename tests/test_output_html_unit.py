"""旧版网页版式渲染：表格、纯文本与审播单分页。"""

from __future__ import annotations

import pytest

from core.output.html import (
    DEFAULT_TXT_HEAD,
    fill_tokens,
    paginate_pairs,
    rundown_document_html,
    rundown_print_rows,
    rundown_table_html,
    text_document,
)

pytestmark = pytest.mark.unit

LABELS = {
    "seq": "序号", "colname": "栏目", "title": "标题",
    "reporter": "记者", "duration": "时长", "source": "来源", "remark": "备注",
}


def _rows():
    return [
        {"id": 1, "colname": "", "title": "第一条", "reporter": "张三",
         "duration": "1:00", "source": "本台", "remark": ""},
        {"id": 2, "colname": "专栏", "title": "第二条", "reporter": "李四",
         "duration": "2:00", "source": "外采", "remark": "备注"},
    ]


def test_fill_tokens_is_single_pass():
    result = fill_tokens("{title} {missing}", {"{title}": "{date}", "{date}": "2026"})
    assert result == "{date} {missing}"


def test_rundown_print_rows_handles_seq_colname_and_blank_rows():
    print_rows, blank_rows = rundown_print_rows(
        ["seq", "colname", "title"], _rows(), "时政", 2)
    assert print_rows[0]["cells"] == ["1", "时政", "第一条"]
    assert print_rows[1]["cells"] == ["2", "专栏", "第二条"]
    assert [row["cells"] for row in blank_rows] == [
        ["3", "", ""], ["4", "", ""]]


def test_rundown_table_html_empty_state():
    html = rundown_table_html(
        columns=["seq", "title"], labels=LABELS, rows=[], full_col="",
        blank_rows=0, sign_lines=[], sign_style=0)
    assert "本单暂无条目" in html
    assert "<th>序号</th>" in html


def test_rundown_table_html_inline_signing():
    html = rundown_table_html(
        columns=["seq", "title", "reporter"], labels=LABELS, rows=_rows(),
        full_col="时政", blank_rows=0, sign_lines=["制作", "审核"], sign_style=1)
    assert "rd-sign-tr" in html
    assert "签字" in html
    assert "rd-sign-line" not in html


def test_rundown_document_html_contains_head_and_table():
    html = rundown_document_html(
        head="今日要闻", subline="播出日期：2026-11-09", columns=["seq", "title"],
        labels=LABELS, rows=_rows(), full_col="", blank_rows=0,
        sign_lines=[], sign_style=0)
    assert "今日要闻" in html
    assert "播出日期：2026-11-09" in html
    assert "<table" in html


def test_paginate_pairs_even_and_odd():
    assert len(paginate_pairs([])) == 0
    one = paginate_pairs([{"n": 1}])
    assert one == [{"a": {"n": 1}, "b": None}]
    three = paginate_pairs([{"n": 1}, {"n": 2}, {"n": 3}])
    assert len(three) == 2
    assert three[0]["b"] == {"n": 2}
    assert three[1]["b"] is None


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
