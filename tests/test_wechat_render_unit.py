"""公众号排版渲染器单测：纯标准库、无数据库、无网络。"""

from __future__ import annotations

import pytest

from core.output import wechat

pytestmark = pytest.mark.unit


def test_render_blocks_inline_and_presets():
    content = (
        "<h2>小标题</h2>"
        "<p>正文<strong>加粗</strong><em>斜体</em></p>"
        "<blockquote><p>引用</p></blockquote>"
        "<ul><li>一</li><li>二</li></ul>"
    )
    standard = wechat.render_article("标题", content, "standard")
    magazine = wechat.render_article("标题", content, "magazine")
    assert standard["preset"] == "standard"
    assert magazine["preset"] == "magazine"
    assert "<h2 style=" in standard["html"]
    assert "加粗" in standard["html"] and "<strong style=" in standard["html"]
    assert "<blockquote style=" in standard["html"]
    assert "<ul style=" in standard["html"] and "<li style=" in standard["html"]
    assert standard["html"] != magazine["html"]
    assert standard["empty"] is False


def test_unknown_preset_falls_back_and_empty_content_marked():
    result = wechat.render_article("标题", "", "does-not-exist")
    assert result["preset"] == wechat.DEFAULT_PRESET
    assert result["empty"] is True
    assert "（正文为空）" not in result["html"]


def test_scripts_events_and_unsafe_links_are_removed():
    content = (
        '<p onclick="evil()">正文'
        '<script>alert(1)</script>'
        '<a href="javascript:alert(1)">坏链</a>'
        '<a href="https://example.com/a?x=1&amp;y=2" target="_blank">好链</a>'
        '</p><style>body{display:none}</style>'
    )
    result = wechat.render_article("标题", content)
    html = result["html"]
    assert "alert(1)" not in html
    assert "javascript:" not in html
    assert "onclick" not in html
    assert "display:none" not in html
    assert 'href="https://example.com/a?x=1&amp;y=2"' in html
    assert 'rel="noopener noreferrer"' in html
    assert result["link_count"] == 1


def test_images_become_placeholders_and_are_counted():
    result = wechat.render_article(
        "标题", '<p><img src="/media/a.jpg" alt="现场图"></p><figure><img src="/x.png"><figcaption>图注</figcaption></figure>')
    assert result["image_count"] == 2
    assert "【图片：现场图（请在公众号后台重新上传）】" in result["html"]
    assert "【图片：图片（请在公众号后台重新上传）】" in result["html"]
    assert "图注" in result["html"]
    assert "<img" not in result["html"]


def test_table_links_lists_and_text_are_reeconstructed():
    content = (
        '<table><caption>表题</caption><thead><tr><th colspan="2">列</th></tr></thead>'
        '<tbody><tr><td>甲</td><td>乙</td></tr></tbody></table>'
        '<ol><li>第一<ol><li>子项</li></ol></li></ol>'
        '<p>第一行<br>第二行</p>'
    )
    result = wechat.render_article("标题", content)
    html = result["html"]
    assert result["table_count"] == 1
    assert "表题" in html
    assert '<table style=' in html and 'colspan="2"' in html
    assert "<ol style=" in html and "子项" in html
    assert "<br>" in html


def test_preview_renders_title_heading_and_escapes_title():
    result = wechat.render_preview("<b>标题</b> & 文字", "<p>正文</p>", "brief")
    assert "<h1 style=" in result["html"]
    assert "&lt;b&gt;标题&lt;/b&gt; &amp; 文字" in result["title_html"]
    assert "正文" in result["html"]
    assert result["body_html"].startswith("<section style=")


def test_theme_tokens_validate_and_compile_without_arbitrary_css():
    assert len(wechat.TOKEN_ORDER) == 6
    tokens = wechat.validate_tokens({
        "body_size": "18px", "line_height": "1.9", "paragraph_gap": "1.5em",
        "text_color": "#123456", "accent_color": "#abcdef", "title_align": "center",
    })
    assert tokens["body_size"] == "18px" and tokens["title_align"] == "center"
    for bad in (
        {"unknown": "x"},
        {"body_size": "99px"},
        {"text_color": "red"},
        {"text_color": "#123456;background-image:url(x)"},
        {"title_align": "justify"},
        {"letter_spacing": "1px"},
        {"subtle_bg": "#fafafa"},
    ):
        with pytest.raises(ValueError):
            wechat.validate_tokens(bad)

    styles = wechat.compile_theme("standard", tokens)
    assert "font-size:18px;" in styles["container"]
    assert "line-height:1.9;" in styles["container"]
    assert "color:#123456;" in styles["container"]
    assert "margin-bottom:1.5em;" in styles["p"]
    assert "color:#abcdef;" in styles["a"]
    assert "text-align:center;" in styles["title"]

    result = wechat.render_article("标题", "<p>正文</p>", "standard", tokens=tokens)
    assert "font-size:18px;" in result["html"]
    assert "margin-bottom:1.5em;" in result["html"]
    assert "color:#123456;" in result["html"]


def test_empty_tokens_keep_previous_rendering():
    content = "<h2>小标题</h2><p>正文<strong>加粗</strong></p>"
    old = wechat.render_article("标题", content, "standard")
    empty = wechat.render_article("标题", content, "standard", tokens={})
    assert old["html"] == empty["html"]
    old_preview = wechat.render_preview("标题", content, "standard")
    empty_preview = wechat.render_preview("标题", content, "standard", tokens={})
    assert old_preview["html"] == empty_preview["html"]


def test_markers_strip_by_default_and_can_be_kept():
    content = (
        "<h1>标题</h1>"
        "<p>【导语】导语内容。</p><p>【同期声】同期声内容。</p>"
        "<p>【现场声】现场声内容。</p><p>正文。</p>"
    )
    stripped = wechat.render_article("标题", content, "standard")
    assert "【导语】" not in stripped["html"]
    assert "导语内容。" in stripped["html"]
    assert stripped["marker_count"] == 3 and stripped["marker_stripped"] == 3
    kept = wechat.render_article("标题", content, "standard", strip_markers=False)
    assert "【导语】" in kept["html"] and "【同期声】" in kept["html"]
    assert kept["marker_stripped"] == 0


def test_leading_title_heading_is_deduplicated():
    result = wechat.render_article("同一标题", "<h1>同一标题</h1><p>正文</p>")
    assert "同一标题" not in result["html"]
    assert "正文" in result["html"]


def test_source_inline_styles_do_not_override_theme():
    content = (
        '<p style="color:#ff0000;position:fixed;">红色正文'
        '<span style="font-size:20px;background:url(x);">放大</span></p>'
        '<blockquote style="color:#123456;"><p>引用</p></blockquote>'
    )
    result = wechat.render_article("标题", content, "standard")
    html = result["html"]
    p_style = html.split("<p style=", 1)[1].split(">", 1)[0]
    assert "color:#ff0000;" not in p_style
    assert "color:#333333;" not in p_style
    assert "position:" not in p_style
    assert "font-size:20px;" not in html
    assert "url(" not in html
    # span 只保留内容，不保留任何局部 style
    assert "放大" in html
    assert "font-size:20px;" not in html
