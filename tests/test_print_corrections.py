"""打印校订载荷（纯逻辑）：编码/解码、白名单清洗与长度上限。"""

from __future__ import annotations

import pytest

from core.print_corrections import (
    MAX_ENCODED,
    PayloadError,
    clean_value,
    decode,
    docform_overrides,
    encode,
    rundown_overrides,
)

pytestmark = pytest.mark.unit


def test_roundtrip_keeps_unicode():
    payload = {"v": 1, "d": {"12": {"title": "县城新区正式通车", "platform": "1"}}}
    token = encode(payload)
    assert token.isascii()
    assert decode(token) == payload


def test_decode_rejects_garbage_and_oversize():
    with pytest.raises(PayloadError):
        decode("not-a-token")
    with pytest.raises(PayloadError):
        decode("A" * (MAX_ENCODED + 1))


def test_clean_value_is_single_line_and_bounded():
    assert clean_value("  标题\n\t第二行  ") == "标题 第二行"
    assert clean_value("x" * 20, 5) == "xxxxx"


def test_docform_overrides_drop_unknown_and_invalid_enum():
    payload = {
        "d": {
            "1": {"title": "改后标题", "status": "1", "platform": "2", "bogus": "x"},
            "2": {"title": "未选中的稿件"},
        }
    }
    assert docform_overrides(payload, [1]) == {
        "1": {"title": "改后标题", "status": "1"}
    }


def test_docform_overrides_accept_custom_platform_code():
    payload = {"d": {"1": {"platform": "wechat"}}}
    assert docform_overrides(payload, [1]) == {}
    assert docform_overrides(
        payload, [1], platform_values={"standard", "newmedia", "wechat"}
    ) == {"1": {"platform": "wechat"}}


def test_rundown_overrides_split_head_and_items():
    payload = {
        "h": {"title": "整单标题", "colname": "时政", "bogus": "x"},
        "i": {
            "7": {"title": "改后条目", "duration": "2:00", "bogus": "x"},
            "9": {"title": "不属于本单"},
        },
    }
    head, items = rundown_overrides(payload, [7])
    assert head == {"title": "整单标题", "colname": "时政"}
    assert items == {"7": {"title": "改后条目", "duration": "2:00"}}


def test_empty_payload_cannot_be_encoded():
    with pytest.raises(PayloadError):
        encode({})
