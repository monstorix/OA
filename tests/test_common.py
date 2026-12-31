"""公共解析/校验函数（纯逻辑，不连库）。"""

from __future__ import annotations

from datetime import date

import pytest

from core import common

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "raw,default,expected",
    [(" 12 ", 0, 12), ("", 0, 0), (None, 5, 5), ("abc", 7, 7), ([], 9, 9)],
)
def test_to_int_is_lenient(raw, default, expected):
    assert common.to_int(raw, default) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [("2026-1-2", date(2026, 1, 2)), ("2026-02-30", None), ("", None), ("abc", None)],
)
def test_parse_date(raw, expected):
    assert common.parse_date(raw) == expected


def test_parse_ids_from_csv_string():
    assert common.parse_ids("1,2,2,0,-3,x") == [1, 2]


def test_parse_ids_from_list():
    assert common.parse_ids(["1,2", "3"]) == [1, 2, 3]


def test_parse_ids_from_querydict_like():
    class FakeForm:
        def getlist(self, key):
            assert key == "ids"
            return ["4", "5,6"]

    assert common.parse_ids(FakeForm()) == [4, 5, 6]


def test_prefix_text_replaces_placeholders():
    text = common.prefix_text("{platform}{type}{col}", "新媒", "消息", "栏目A、栏目B")
    assert text == "【新媒】【消息】【栏目A】【栏目B】"


def test_prefix_text_blank_returns_empty():
    assert common.prefix_text("   ", "新媒", "消息", "栏目") == ""
    assert common.prefix_text("", "新媒", "消息", "栏目") == ""


def test_prefix_text_empty_platform_leaves_no_brackets():
    assert common.prefix_text("{platform}x", "", "", "") == "x"


@pytest.mark.parametrize(
    "pass1,pass2,expected",
    [
        ("short", None, "密码必须为 8-64 位"),
        ("A" * 65, None, "密码必须为 8-64 位"),
        ("aaaaaaaa", None, "密码不能是重复的同一字符"),
        ("12345678", None, "密码过于常见，请更换更复杂的密码"),
        ("Zx9Qw2Lm", "Zx9Qw2Ln", "两次输入的密码不一致"),
        ("Zx9Qw2Lm", "Zx9Qw2Lm", ""),
        ("Ab1!xyz9", None, ""),
        ("Ab1!xyz9", " Ab1!xyz9 ", ""),
    ],
)
def test_password_error(pass1, pass2, expected):
    assert common.password_error(pass1, pass2) == expected


@pytest.mark.parametrize(
    "name,expected",
    [
        ("", "用户名不能为空"),
        ("a" * 21, "用户名不能超过 20 字"),
        ("bad\nname", "用户名不能包含换行或控制字符"),
        ("张三", ""),
    ],
)
def test_username_error(name, expected):
    assert common.username_error(name) == expected


def test_paginate_boundaries_match_old_helpers():
    rows = list(range(1, 46))
    items, page, pages, total = common.paginate(rows, "2", 20)
    assert (page, pages, total, len(items), items[0]) == (2, 3, 45, 20, 21)
    assert common.paginate(rows, "0", 20)[1] == 1
    assert common.paginate(rows, "abc", 20)[1] == 1
    items, page, _, _ = common.paginate(rows, "99", 20)
    assert (page, len(items)) == (3, 5)
    assert common.paginate([], "5", 20) == ([], 1, 1, 0)


def test_short_datetime_formats():
    from core.doclist import short_datetime

    assert short_datetime("2026-09-24 20:00:00") == "09-24 20:00"
    assert short_datetime("2026-09-24") == "09-24"
    assert short_datetime("") == ""


def test_doc_save_form_rejects_oversized_payload_fields():
    from core.forms import DocSaveForm

    oversized_content = DocSaveForm({
        "DocTitle": "标题",
        "EditorContent": "<p>" + ("字" * (DocSaveForm.MAX_EDITOR_CHARS + 1)) + "</p>",
    })
    assert not oversized_content.is_valid()
    assert "正文过长" in oversized_content.first_error

    oversized_diff = DocSaveForm({
        "DocTitle": "标题",
        "EditorContent": "<p>正文</p>",
        "RevDiff": "I\x1f" + ("x" * (DocSaveForm.MAX_REV_DIFF_CHARS + 1)),
    })
    assert not oversized_diff.is_valid()
    assert "差异" in oversized_diff.first_error

    oversized_title = DocSaveForm({
        "DocTitle": "标" * 201,
        "EditorContent": "<p>正文</p>",
    })
    assert not oversized_title.is_valid()
    assert "标题" in oversized_title.first_error
