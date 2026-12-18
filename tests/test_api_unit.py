"""API 纯逻辑用例：文本化/同期声、令牌哈希、参数解析、旧浏览器放行。

不连数据库；端点行为见 `test_api_integration.py`。
"""

from __future__ import annotations

import pytest
from django.test import RequestFactory

from core.api import ALL_SCOPES
from core.api.auth import hash_token, new_token, parse_scopes, scope_error
from core.api.http import ApiParamError, fmt_date, fmt_datetime, int_param
from core.api.text import (
    has_scene_marker,
    has_sync_marker,
    html_to_plain,
    paragraphs,
)
from core.api.tokens import create, parse_expires
from core import semantic_rules
from core.legacy import should_intercept


@pytest.mark.unit
def test_html_to_plain_keeps_blocks_and_spaces():
    html = "<p>主持人：今天上午报道。</p><p>第二部分</p>"
    assert html_to_plain(html) == "主持人：今天上午报道。\n\n第二部分"


@pytest.mark.unit
def test_html_to_plain_drops_script_and_entities():
    html = "<p>A &amp; B</p><script>alert(1)</script><p>C&nbsp;D</p>"
    assert html_to_plain(html) == "A & B\n\nC D"


@pytest.mark.unit
def test_html_to_plain_empty():
    assert html_to_plain("") == ""
    assert html_to_plain(None) == ""


@pytest.mark.unit
@pytest.mark.parametrize(
    "text, expected",
    [
        ("【同期声】现场画面", True),
        ("【同期声：】现场画面", True),
        ("（同期声）现场画面", True),
        ("(同期声)现场画面", True),
        ("同期声：现场画面", True),
        ("同期声:现场画面", True),
        ("  【同期声】前导空格", True),
        ("主持人介绍同期声", False),
        ("正文提到（同期声）但不是段首", False),
    ],
)
def test_sync_marker_variants(text, expected):
    assert has_sync_marker(text) is expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "text, expected",
    [
        ("【现场声】机器轰鸣", True),
        ("【现场声：】机器轰鸣", True),
        ("（现场声）机器轰鸣", True),
        ("(现场声)机器轰鸣", True),
        ("现场声：机器轰鸣", True),
        ("现场声:机器轰鸣", True),
        ("主持人介绍现场声", False),
        ("正文提到（现场声）但不是段首", False),
    ],
)
def test_scene_marker_variants(text, expected):
    assert has_scene_marker(text) is expected


@pytest.mark.unit
def test_nonstandard_sync_and_scene_labels_use_config_rules():
    assert has_sync_marker("【同期声 职务 姓名：现场内容】") is True
    assert has_scene_marker("【现场声 记者 张三：机器轰鸣】") is True
    rows = paragraphs(
        "<p>【同期声 职务 姓名：现场内容】</p>"
        "<p>【现场声 记者 张三：机器轰鸣】</p>"
    )
    assert [row["kind"] for row in rows] == ["sync", "scene"]
    assert rows[0]["role"] == "sync"
    assert rows[1]["role"] == "scene"
    assert rows[0]["marker"].startswith("【同期声")
    assert rows[1]["marker"].startswith("【现场声")


@pytest.mark.unit
def test_semantic_rules_can_be_overridden(tmp_path, monkeypatch):
    rules = tmp_path / "semantic_rules.toml"
    rules.write_text(
        "[[labels]]\n"
        "name = \"口播\"\n"
        "kind = \"sync\"\n"
        "role = \"sync\"\n"
        "patterns = ['^【口播】']\n",
        encoding="utf-8",
    )
    from django.core.cache import cache

    monkeypatch.setenv("OA_SEMANTIC_RULES", str(rules))
    cache.clear()
    assert semantic_rules.classify_text("【口播】内容")[0] == "sync"
    cache.clear()


@pytest.mark.unit
def test_paragraphs_index_and_kind():
    html = (
        "<p>【导语】主持人：今天上午报道。</p>"
        "<p>【同期声】施工现场。</p>"
        "<p><br></p>"
        "<p>结尾</p>"
    )
    rows = paragraphs(html)
    assert [row["index"] for row in rows] == [1, 2, 3]
    assert [row["kind"] for row in rows] == ["normal", "sync", "normal"]
    assert [row["role"] for row in rows] == ["lead", "sync", "body"]
    assert rows[0]["marker"] == "【导语】"
    assert rows[1]["text"] == "【同期声】施工现场。"


@pytest.mark.unit
def test_paragraphs_strip_leading_title_only():
    html = "<p>测试标题</p><p>正文</p><p>测试标题</p>"
    rows = paragraphs(html, title="测试标题")
    assert [row["text"] for row in rows] == ["正文", "测试标题"]


@pytest.mark.unit
def test_title_html_filter_keeps_inline_markup():
    html = '<p><strong>【标题】</strong>测试标题</p><p>正文</p>'
    assert semantic_rules.strip_leading_title_html(html, "测试标题") == "<p>正文</p>"


@pytest.mark.unit
def test_paragraphs_scene_and_signature_roles():
    html = (
        "<p>【正文】今天上午报道。</p>"
        "<p>【现场声】机器轰鸣。</p>"
        "<p>记者/张三</p>"
    )
    rows = paragraphs(html)
    assert rows[0]["role"] == "body"
    assert rows[0]["marker"] == "【正文】"
    assert rows[1]["kind"] == "scene"
    assert rows[1]["role"] == "scene"
    assert rows[1]["marker"] == "【现场声】"
    assert rows[2]["role"] == "signature"


@pytest.mark.unit
def test_signature_only_at_end():
    rows = paragraphs("<p>记者/张三</p><p>后面还有正文。</p>")
    assert rows[0]["role"] == "body"
    assert rows[1]["role"] == "body"


@pytest.mark.unit
def test_paragraphs_can_disable_sync():
    rows = paragraphs("<p>【同期声】施工</p><p>【现场声】机器</p>", mark_sync=False)
    assert [row["kind"] for row in rows] == ["normal", "normal"]
    assert [row["role"] for row in rows] == ["sync", "scene"]


@pytest.mark.unit
def test_token_hash_and_format():
    raw = new_token()
    assert raw.startswith("oa_") and len(raw) > 20
    digest = hash_token(raw)
    assert len(digest) == 64 and digest == hash_token(raw)


@pytest.mark.unit
def test_scope_parse_and_validate():
    assert parse_scopes("docs.read, docs.text ,docs.read") == ["docs.read", "docs.text"]
    assert scope_error(["docs.read"]) == ""
    assert "未知 scope" in scope_error(["docs.write"])
    assert scope_error([]) != ""
    assert "docs.read" in ALL_SCOPES


@pytest.mark.unit
def test_expires_parsing():
    from datetime import datetime

    assert parse_expires("") is None
    assert parse_expires("2026-12-31") == datetime(2026, 12, 31, 23, 59, 59)
    assert parse_expires("2026-12-31 08:30:00") == datetime(2026, 12, 31, 8, 30, 0)
    with pytest.raises(ValueError):
        parse_expires("2026/12/31")


@pytest.mark.unit
def test_token_create_validation_before_db():
    """非法输入必须在写库前报错（GUI 与 CLI 共用这些校验）。"""
    with pytest.raises(ValueError, match="未知 scope"):
        create("字幕制作", ["docs.write"], "")
    with pytest.raises(ValueError, match="至少需要一个 scope"):
        create("字幕制作", [], "")
    with pytest.raises(ValueError, match="用途/调用方名称"):
        create("   ", ["docs.read"], "")
    with pytest.raises(ValueError, match="不能超过 50 字"):
        create("x" * 51, ["docs.read"], "")
    with pytest.raises(ValueError, match="到期日"):
        create("字幕制作", ["docs.read"], "2026/12/31")


@pytest.mark.unit
def test_int_param_bounds():
    request = RequestFactory().get("/api/v1/docs", {"page_size": "1000"})
    with pytest.raises(ApiParamError):
        int_param(request, "page_size", 20, minimum=1, maximum=100)

    request = RequestFactory().get("/api/v1/docs", {"page": "abc"})
    with pytest.raises(ApiParamError):
        int_param(request, "page", 1)

    assert int_param(RequestFactory().get("/api/v1/docs"), "page", 1) == 1


@pytest.mark.unit
def test_datetime_format_helpers():
    from datetime import datetime

    assert fmt_datetime(datetime(2026, 11, 6, 9, 12, 3)) == "2026-11-06 09:12:03"
    assert fmt_date(datetime(2026, 11, 6, 9, 12, 3)) == "2026-11-06"
    assert fmt_datetime(None) == ""


@pytest.mark.unit
def test_api_paths_bypass_legacy_browser_gate():
    request = RequestFactory().get("/api/v1/docs", HTTP_USER_AGENT="Mozilla/5.0 (MSIE 9.0)")
    assert should_intercept(request) is False
    request = RequestFactory().get("/docs/", HTTP_USER_AGENT="Mozilla/5.0 (MSIE 9.0)")
    assert should_intercept(request) is True
