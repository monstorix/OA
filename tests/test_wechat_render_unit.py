"""内容编发渲染器单测：纯标准库、无数据库、无网络。"""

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
    assert "text-indent:2em;" in standard["html"]
    assert "加粗" in standard["html"] and "<strong style=" in standard["html"]
    assert "font-weight:700;" in standard["html"]
    assert "font-style:normal;font-weight:600;" in standard["html"]
    assert "<blockquote" not in standard["html"]
    assert "padding:10px 14px;background:#f6f7f9;border-left:3px solid #b8c4d4;color:#333333;" in standard["html"]
    assert "<ul style=" in standard["html"] and "<li style=" in standard["html"]
    assert standard["html"] != magazine["html"]
    assert standard["empty"] is False


def test_builtin_presets_have_typography_basis_and_paragraph_indent():
    slugs = list(wechat.PRESETS)
    assert slugs == ["standard", "magazine", "brief"]
    assert wechat.PRESETS["standard"]["label"] == "标准通讯"
    assert wechat.PRESETS["brief"]["label"] == "政务简报"
    for slug in slugs:
        preset = wechat.PRESETS[slug]
        assert preset["basis"]
        assert preset["summary"]
        assert "text-indent:2em;" in preset["p"]
        assert "font-weight:700;" in preset["strong"]
        assert "font-style:italic" not in preset["scene"]
        assert "letter-spacing:0;" in preset["container"]
    assert "仿宋" in wechat.TOKEN_SPECS["font_family"]["options"][-1][1]
    assert "FangSong" in wechat.PRESETS["brief"]["container"]
    assert "Songti SC" in wechat.PRESETS["magazine"]["container"]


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
    assert "【图片：现场图（请在编辑器后台重新上传）】" in result["html"]
    assert "【图片：图片（请在编辑器后台重新上传）】" in result["html"]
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


def test_body_html_contains_single_copy_of_article():
    """服务端内容供给只输出一份正文，且不把开头重复标题再带进正文。"""
    content = (
        "<h1>测试标题</h1>"
        "<p>【导语】导语唯一片段</p>"
        "<p>【正文】正文唯一片段</p>"
        "<p>结尾唯一片段</p>"
    )
    result = wechat.render_preview("测试标题", content, "standard", strip_markers=True)
    body = result["body_html"]
    assert body.count("导语唯一片段") == 1
    assert body.count("正文唯一片段") == 1
    assert body.count("结尾唯一片段") == 1
    assert body.count("<section") == 1
    assert "测试标题" not in body


def test_theme_tokens_validate_and_compile_without_arbitrary_css():
    assert len(wechat.TOKEN_ORDER) == 13
    tokens = wechat.validate_tokens({
        "font_family": "song", "body_size": "18px", "line_height": "1.9",
        "letter_spacing": "1px", "paragraph_indent": "0",
        "paragraph_gap": "1.5em", "text_color": "#123456",
        "body_align": "left", "title_color": "#654321",
        "title_align": "center", "strong_weight": "800",
        "accent_color": "#abcdef", "subtle_bg": "#fafafa",
    })
    assert tokens["body_size"] == "18px" and tokens["title_align"] == "center"
    assert tokens["font_family"] == "song" and tokens["body_align"] == "left"
    assert tokens["paragraph_indent"] == "0" and tokens["strong_weight"] == "800"
    for bad in (
        {"unknown": "x"},
        {"body_size": "99px"},
        {"text_color": "red"},
        {"text_color": "#123456;background-image:url(x)"},
        {"title_align": "justify"},
        {"font_family": "Comic Sans"},
        {"letter_spacing": "3px"},
        {"paragraph_indent": "3em"},
        {"strong_weight": "900"},
        {"body_align": "diagonal"},
        {"title_color": "red"},
        {"subtle_bg": "red"},
    ):
        with pytest.raises(ValueError):
            wechat.validate_tokens(bad)

    styles = wechat.compile_theme("standard", tokens)
    assert "font-size:18px;" in styles["container"]
    assert "line-height:1.9;" in styles["container"]
    assert "color:#123456;" in styles["container"]
    assert "font-family:'Songti SC','SimSun',serif;" in styles["container"]
    assert "letter-spacing:1px;" in styles["container"]
    assert "margin-bottom:1.5em;" in styles["p"]
    assert "text-align:left;" in styles["p"]
    assert "color:#abcdef;" in styles["a"]
    assert "text-align:center;" in styles["title"]
    assert "color:#654321;" in styles["title"]
    assert "background-color:#fafafa;" in styles["sync"]
    assert "background:#fafafa;" in styles["blockquote"]

    result = wechat.render_article("标题", "<p>正文</p>", "standard", tokens=tokens)
    assert "font-size:18px;" in result["html"]
    assert "margin-bottom:1.5em;" in result["html"]
    assert "color:#123456;" in result["html"]
    assert "font-family:'Songti SC','SimSun',serif;" in result["html"]
    assert "letter-spacing:1px;" in result["html"]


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


@pytest.mark.parametrize(
    "content, speaker_text, content_text",
    [
        ("<p>【同期声 职务 姓名：现场内容】</p>", "职务 姓名：现场内容", "现场内容"),
        ("<p>【同期声 职务姓名：现场内容】</p>", "职务姓名：现场内容", "现场内容"),
        ("<p>【现场声 记者 张三：机器轰鸣】</p>", "记者 张三：机器轰鸣", "机器轰鸣"),
        ("<p>【同期声 张三：内容】</p>", "张三：内容", "内容"),
        ("<p>（同期声 张三：内容）</p>", "张三：内容", "内容"),
        ("<p>【同期声 张三】内容</p>", "张三：内容", "内容"),
        ("<p>【同期声：】现场画面</p>", "现场画面", "现场画面"),
        ("<p>【导语：导语内容】</p>", "导语内容", "导语内容"),
    ],
)
def test_full_bracket_markers_strip_closing_bracket(content, speaker_text, content_text):
    # 默认保留同期声/现场声的职务、姓名及分隔冒号，仅剥离标签外壳与配对尾括号。
    speaker = wechat.render_article("标题", content, "standard")
    assert speaker_text in speaker["html"]
    for marker_piece in ("【", "】", "（", "）"):
        assert marker_piece not in speaker["html"]
    assert speaker["marker_count"] == 1 and speaker["marker_stripped"] == 1
    assert speaker["info_mode"] == "speaker"

    # 显式仅保留正文内容时，职务/姓名随标记一并移除。
    plain = wechat.render_article(
        "标题", content, "standard", info_mode="content"
    )
    assert content_text in plain["html"]
    if speaker_text != content_text:
        assert "职务" not in plain["html"] and "张三" not in plain["html"]
    for marker_piece in ("【", "】", "（", "）"):
        assert marker_piece not in plain["html"]

    kept = wechat.render_article("标题", content, "standard", strip_markers=False)
    assert content.split(">")[1].split("<")[0] in kept["html"]
    assert kept["marker_count"] == 1 and kept["marker_stripped"] == 0


def test_full_bracket_marker_handles_inline_nodes_and_balanced_nested_brackets():
    result = wechat.render_article(
        "标题",
        "<p><strong>【同期声 张三：</strong>内容<span>】</span></p>",
        "standard",
    )
    html = result["html"]
    assert "张三：" in html and "内容" in html
    assert "【" not in html and "】" not in html

    plain = wechat.render_article(
        "标题",
        "<p><strong>【同期声 张三：</strong>内容<span>】</span></p>",
        "standard",
        info_mode="content",
    )
    assert "张三" not in plain["html"] and "内容" in plain["html"]

    nested = wechat.render_article(
        "标题", "<p>【同期声 张三：他说【好】】</p>", "standard"
    )
    assert "张三：他说【好】" in nested["html"]
    assert nested["html"].count("】") == 1

    unbalanced = wechat.render_article(
        "标题", "<p>【同期声 张三：内容【好】</p>", "standard"
    )
    assert "张三：内容【好】" in unbalanced["html"]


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


def test_marker_keyword_blocks_use_sections_and_individual_styles():
    content = "<p>【导语】导语内容。</p><p>【同期声 张三：同期声内容。</p>"
    result = wechat.render_article(
        "标题", content, "standard",
        markers={
            "导语": {"variant": "soft", "background": "#eef4fb", "accent": "", "bold": True},
            "同期声": {"variant": "bar", "background": "", "accent": "#ff0000", "bold": False},
        },
    )
    html = result["html"]
    assert "【导语】" not in html and "【同期声" not in html
    assert "<blockquote" not in html
    assert "background-color:#eef4fb;" in html
    assert "font-weight:700;" in html
    assert "border-left:4px solid #ff0000;" in html
    assert html.count("<section ") >= 3


def test_marker_settings_validate_and_legacy_tokens_still_work():
    assert wechat.validate_markers({}) == {}
    assert wechat.validate_markers({"导语": {"variant": "inherit", "bold": True}}) == {
        "导语": {"variant": "inherit", "background": "", "accent": "", "bold": True}
    }
    for bad in (
        {"bad keyword": {"variant": "soft"}},
        {"导语": {"variant": "unknown"}},
        {"导语": {"variant": "soft", "background": "red"}},
        {"导语": {"variant": "soft", "unknown": "x"}},
    ):
        with pytest.raises(ValueError):
            wechat.validate_markers(bad)
    result = wechat.render_article(
        "标题", "<p>【导语】内容</p>", "standard",
        markers={"导语": {"variant": "plain", "bold": True}},
    )
    assert "<section " in result["html"]  # 根容器
    assert "padding:8px 12px" not in result["html"]


def test_element_overrides_inherit_from_global_tokens():
    assert wechat.validate_elements({}) == {}
    cleaned = wechat.validate_elements({
        "h2": {
            "font_size": "24px", "line_height": "", "color": "#ff0000",
            "font_weight": "600", "text_align": "center",
        },
        "p": {"line_height": "2.1"},
        "blockquote": {"font_size": "15px"},
    })
    assert cleaned == {
        "h2": {
            "font_size": "24px", "color": "#ff0000",
            "font_weight": "600", "text_align": "center",
        },
        "p": {"line_height": "2.1"},
        "blockquote": {"font_size": "15px"},
    }
    for bad in (
        {"unknown": {"font_size": "18px"}},
        {"h2": {"unknown": "x"}},
        {"h2": {"font_size": "99px"}},
        {"h2": {"color": "red"}},
        {"h2": {"font_weight": "900"}},
        {"h2": {"text_align": "diagonal"}},
    ):
        with pytest.raises(ValueError):
            wechat.validate_elements(bad)

    tokens = {"body_size": "18px", "line_height": "1.9", "text_color": "#123456"}
    styles = wechat.compile_theme("standard", tokens, cleaned)
    assert "font-size:18px;" in styles["p"]
    assert "line-height:2.1;" in styles["p"]
    assert "color:#123456;" in styles["p"]
    assert "font-size:24px;" in styles["h2"]
    assert "line-height:1.9;" in styles["h2"]
    assert "color:#ff0000;" in styles["h2"]
    assert "font-weight:600;" in styles["h2"]
    assert "text-align:center;" in styles["h2"]
    assert "font-size:15px;" in styles["blockquote"]
    assert "font-size:15px;" in styles["quote_p"]
    defaults = wechat.element_defaults("standard")
    assert defaults["blockquote"]["font_size"] == "16px"
    assert defaults["blockquote"]["text_align"] == "justify"

    result = wechat.render_article(
        "标题", "<h2>小标题</h2><blockquote><p>引用</p></blockquote>",
        "standard", tokens=tokens, elements=cleaned,
    )
    html = result["html"]
    assert "font-size:24px;" in html
    assert "color:#ff0000;" in html
    assert "font-size:15px;" in html


def test_paragraph_indent_and_strong_element_overrides():
    tokens = wechat.validate_tokens({"paragraph_indent": "0", "strong_weight": "800"})
    styles = wechat.compile_theme("standard", tokens)
    for slot in ("p", "quote_p", "lead", "sync", "scene"):
        assert "text-indent:0;" in styles[slot], slot
    assert "font-weight:800;" in styles["strong"]

    cleaned = wechat.validate_elements({
        "p": {"text_indent": "1em"},
        "strong": {"color": "#aa0000", "font_weight": "600"},
        "em": {"font_weight": "500"},
        "h4": {"font_size": "17px"},
    })
    styles = wechat.compile_theme("brief", {}, cleaned)
    assert "text-indent:1em;" in styles["p"]
    assert "color:#aa0000;" in styles["strong"]
    assert "font-weight:600;" in styles["strong"]
    assert "font-weight:500;" in styles["em"]
    assert "font-size:17px;" in styles["h4"]

    result = wechat.render_article(
        "标题", "<h4>四级</h4><p>正文<strong>加粗</strong><em>强调</em></p>",
        "brief", elements=cleaned,
    )
    html = result["html"]
    assert "text-indent:1em;" in html
    assert "color:#aa0000;" in html
    assert "font-weight:600;" in html
    assert "font-weight:500;" in html

    for bad in (
        {"strong": {"text_indent": "2em"}},
        {"p": {"text_indent": "3em"}},
        {"strong": {"font_size": "18px"}},
    ):
        with pytest.raises(ValueError):
            wechat.validate_elements(bad)
    defaults = wechat.element_defaults("standard")
    assert defaults["p"]["text_indent"] == "2em"
    assert defaults["strong"]["font_weight"] == "700"
    bases = wechat.token_base_values("standard")
    assert bases["font_family"] == "系统默认"
    assert bases["paragraph_indent"] == "缩进 2 字符"
    assert bases["strong_weight"] == "加粗"


def test_custom_marker_keyword_styles_without_semantic_label():
    result = wechat.render_article(
        "标题", "<p>【关注】这是关注段。</p><p>正文。</p>", "standard",
        markers={
            "关注": {
                "variant": "soft", "background": "#eef4fb", "accent": "",
                "bold": True, "font_size": "17px", "text_color": "#0055aa",
            },
        },
    )
    html = result["html"]
    assert "【关注】" not in html
    assert "这是关注段。" in html
    assert "background-color:#eef4fb;" in html
    assert "font-size:17px;" in html
    assert "color:#0055aa;" in html
    assert "font-weight:700;" in html
    assert result["marker_count"] == 1
    assert result["marker_stripped"] == 1

    inherited = wechat.render_article(
        "标题", "<p>【关注】这是关注段。</p>", "standard",
        markers={"关注": {"variant": "inherit", "font_size": "15px"}},
    )
    assert "font-size:15px;" in inherited["html"]
    assert inherited["marker_count"] == 1
    assert inherited["html"].count("<section ") == 1


def test_manual_block_styles_override_roles_and_marker_styles():
    content = "<p>没有标记的段落。</p><p>第二段没有标记。</p><h2>小标题</h2>"
    base = wechat.render_article("标题", content, "standard")
    assert [block["id"] for block in base["blocks"]] == ["b1", "b2"]
    assert base["blocks"][0]["auto_style"] == "body"
    assert base["blocks"][0]["manual"] is False
    catalog = {item["key"]: item for item in base["style_catalog"]}
    assert set(catalog) >= {"body", "lead", "sync", "scene", "signature"}

    themed = wechat.render_article(
        "标题", content, "standard", block_styles={"b1": "sync"}
    )
    sync_style = wechat.compile_theme("standard")["sync"]
    assert sync_style in themed["html"]
    assert themed["blocks"][0]["style_key"] == "sync"
    assert themed["blocks"][0]["style_label"] == "同期声"
    assert themed["blocks"][0]["manual"] is True
    assert themed["blocks"][1]["style_key"] == "body"
    assert themed["manual_style_count"] == 1

    markers = {
        "关注": {"variant": "soft", "background": "#eef4fb", "accent": "", "bold": True},
    }
    marked = wechat.render_article(
        "标题", content, "standard", markers=markers,
        block_styles={"b2": "marker:关注"},
    )
    assert "background-color:#eef4fb;" in marked["html"]
    assert "font-weight:700;" in marked["html"]
    assert marked["blocks"][1]["style_key"] == "marker:关注"
    assert marked["blocks"][1]["style_label"] == "关注（浅底色块）"
    marker_catalog = {item["key"]: item for item in marked["style_catalog"]}
    assert marker_catalog["marker:关注"]["label"] == "关注（浅底色块）"

    ignored = wechat.render_article(
        "标题", content, "standard", block_styles={"b1": "not-a-style"}
    )
    assert ignored["blocks"][0]["style_key"] == "body"
    assert ignored["blocks"][0]["manual"] is False
    assert ignored["manual_style_count"] == 0


def test_editor_targets_are_only_emitted_in_designer_mode():
    content = (
        "<p>【导语】导语内容。</p><h2>小标题</h2>"
        "<p>正文内容。</p><blockquote><p>引用内容。</p></blockquote>"
        "<ul><li>要点</li></ul><hr>"
        "<table><tr><th>项</th><td>值</td></tr></table>"
        "<p><img src=\"/a.jpg\" alt=\"示例\"></p>"
        "<p>（记者 李明）</p>"
    )
    publish = wechat.render_preview("标题", content, "standard")
    assert "data-ws-target" not in publish["html"]
    assert publish["editor_targets"] is False

    designer = wechat.render_preview("标题", content, "standard", editor_targets=True)
    assert designer["editor_targets"] is True
    html = designer["html"]
    for target in (
        "title", "container", "lead", "h2", "body", "blockquote",
        "ul", "li", "hr", "table", "img", "signature",
    ):
        assert 'data-ws-target="%s"' % target in html
    # 署名段落的编辑态目标被替换为 signature，而不是重复保留 body。
    signature_chunk = html[html.index('data-ws-target="signature"') - 80:]
    assert 'data-ws-target="signature"' in signature_chunk


def test_decorations_validation_and_rendering():
    assert wechat.validate_decorations(None) == wechat.default_decorations()
    deco = {
        "title": {"asset": "rule_tag", "label": "独家", "color": "#aa0000"},
        "divider": {"asset": "dots", "label": "", "color": ""},
        "signature": {"asset": "stamp", "label": "完", "color": ""},
    }
    normalized = wechat.validate_decorations(deco)
    assert normalized["title"]["color"] == "#AA0000"
    assert normalized["divider"]["asset"] == "dots"

    bad_cases = [
        {"unknown": {}},
        {"title": {"asset": "bad"}},
        {"title": {"asset": "tag", "label": "123456789"}},
        {"divider": {"asset": "dots", "label": "x"}},
        {"title": {"asset": "rule", "color": "red"}},
        {"title": {"asset": "rule", "extra": 1}},
        {"title": "tag"},
        {"blocks": {"unknown": {"asset": "left-bar"}}},
        {"blocks": {"body": {"asset": "bad"}}},
        {"blocks": {"body": {"asset": "left-bar", "label": "要点"}}},
        {"blocks": {"body": {"asset": "label", "label": "1234567"}}},
        {"blocks": {"body": {"asset": "card", "background": "red"}}},
        {"blocks": {"body": {"asset": "card", "extra": 1}}},
    ]
    for bad in bad_cases:
        with pytest.raises(ValueError):
            wechat.validate_decorations(bad)

    content = "<p>正文内容。</p><hr><p>（记者 李明）</p>"
    result = wechat.render_preview("测试标题", content, "standard", decorations=deco)
    html = result["html"]
    assert "border-top:3px solid #AA0000;" in html
    assert ">独家</span>" in html
    assert ">· · ·</p>" in html
    assert ">完</span>" in html
    assert result["decorations"]["title"]["asset"] == "rule_tag"

    escaped = wechat.render_preview(
        "标题", "<p>正文</p>", "standard",
        decorations={"title": {"asset": "tag", "label": "<x>&"}},
    )
    assert "&lt;x&gt;&amp;" in escaped["html"]
    assert "<x>&" not in escaped["html"]

    target_decoration = wechat.render_preview(
        "标题", "<p>正文</p><hr><p>（记者 李明）</p>", "standard",
        decorations={"divider": {"asset": "diamond"}, "signature": {"asset": "stamp"}},
        editor_targets=True,
    )["html"]
    assert 'data-ws-target="hr">◆</p>' in target_decoration
    assert 'data-ws-target="signature"' in target_decoration

    plain = wechat.render_preview("标题", content, "standard")
    assert "· · ·" not in plain["html"] and ">完</span>" not in plain["html"]

    block_deco = {
        "blocks": {
            "body": {"asset": "left-bar", "color": "#aa0000"},
            "blockquote": {"asset": "card", "background": "#F0F4FA"},
            "li": {"asset": "label"},
        }
    }
    block_html = wechat.render_preview(
        "标题",
        "<p>正文第一段。</p><blockquote><p>引用内容</p></blockquote>"
        "<ul><li>条目一</li></ul>",
        "standard", decorations=block_deco,
    )["html"]
    assert "border-left:4px solid #AA0000;" in block_html
    assert "background-color:#F0F4FA;" in block_html
    assert "border:1px solid" in block_html and ">要点</span>" in block_html
    assert wechat.validate_decorations(block_deco)["blocks"]["li"]["label"] == "要点"

    marker_deco = {
        "markers": {
            "导语": {"asset": "label", "label": "重点", "color": "#aa0000"},
            "关注": {"asset": "left-bar", "color": "#1155aa"},
        }
    }
    normalized_marker = wechat.validate_decorations(marker_deco)
    assert normalized_marker["markers"]["导语"]["asset"] == "label"
    with pytest.raises(ValueError):
        wechat.validate_decorations({"markers": {"bad keyword": {"asset": "left-bar"}}})
    marker_html = wechat.render_preview(
        "标题",
        "<p>【导语】导语段落内容。</p><p>【关注】关注段落内容。</p>",
        "standard",
        markers={
            "导语": {"variant": "soft", "background": "#eef4fb"},
            "关注": {"variant": "card", "accent": "#1155aa"},
        },
        decorations=marker_deco,
    )["html"]
    assert ">重点</span>" in marker_html
    assert "border-left:4px solid #1155AA;" in marker_html


def test_style_catalog_prioritizes_customized_styles_and_puts_body_last():
    catalog = wechat.style_catalog("standard")
    keys = [item["key"] for item in catalog]
    assert keys[-1] == "body"
    assert set(keys) == {"body", "lead", "sync", "scene", "signature"}
    assert all(item["customized"] for item in catalog if item["key"] != "body")
    assert catalog[-1]["customized"] is False

    marked = wechat.style_catalog(
        "standard",
        markers={"关注": {"variant": "soft", "background": "#eef4fb", "accent": "", "bold": True}},
    )
    marked_keys = [item["key"] for item in marked]
    assert marked_keys[0] == "marker:关注"
    assert marked[0]["customized"] is True and marked[0]["group"] == "keyword"
    assert marked_keys[-1] == "body"
    assert all(item["customized"] for item in marked if item["key"] != "body")

    # 角色样式与默认正文完全一致时归入基础样式，不抢占已定制样式。
    p_style = wechat.PRESETS["standard"]["p"]
    same_as_body = wechat.style_catalog("standard", base_styles={"p": p_style, "sync": p_style})
    by_key = {item["key"]: item for item in same_as_body}
    assert by_key["sync"]["customized"] is False
    ordered = [item["key"] for item in same_as_body]
    assert ordered.index("sync") > ordered.index("lead")
    assert ordered[-1] == "body"


def test_exclude_blocks_omits_paragraph_but_keeps_metadata_for_restore():
    content = "<p>第一段。</p><p>需要删除的多余段落。</p><p>第三段。</p>"
    result = wechat.render_article(
        "标题", content, "standard", exclude_blocks=["b2"]
    )
    assert "需要删除的多余段落" not in result["html"]
    assert "第一段" in result["html"] and "第三段" in result["html"]
    assert [block["id"] for block in result["blocks"]] == ["b1", "b2", "b3"]
    assert result["blocks"][1]["included"] is False
    assert result["blocks"][0]["included"] is True
    assert result["hidden_block_count"] == 1
    assert result["manual_style_count"] == 0

    # 隐藏的段落即使带手动样式也不计入已输出手动样式数；恢复后保留样式覆盖
    hidden = wechat.render_article(
        "标题", content, "standard",
        block_styles={"b2": "sync"}, exclude_blocks=["b2"],
    )
    assert hidden["blocks"][1]["style_key"] == "sync"
    assert hidden["blocks"][1]["included"] is False
    assert "需要删除的多余段落" not in hidden["html"]
    assert hidden["manual_style_count"] == 0
    restored = wechat.render_article(
        "标题", content, "standard", block_styles={"b2": "sync"}
    )
    assert restored["blocks"][1]["style_key"] == "sync"
    assert restored["blocks"][1]["included"] is True
    assert "需要删除的多余段落" in restored["html"]


def test_block_ids_stay_stable_when_roles_are_excluded():
    content = (
        "<p>【导语】导语。</p><p>普通正文一。</p>"
        "<p>【同期声】同期声。</p><p>普通正文二。</p>"
    )
    full = wechat.render_article("标题", content, "standard")
    assert [block["id"] for block in full["blocks"]] == ["b1", "b2", "b3", "b4"]
    excluded = wechat.render_article(
        "标题", content, "standard", exclude_roles=["sync"]
    )
    assert [block["id"] for block in excluded["blocks"]] == ["b1", "b2", "b4"]


def test_components_validate_compile_and_whitelist():
    defaults = wechat.validate_components(None)
    assert defaults["quote"] == "bar"
    assert defaults["table"] == {"variant": "bordered", "wrap": 0}
    assert wechat.resolve_components({"lead": "card"}, defaults)["lead"] == "card"
    assert wechat.resolve_components({"table": {"wrap": 1}}, defaults)["table"] == {
        "variant": "bordered", "wrap": 1,
    }
    for bad in (
        {"unknown": "plain"},
        {"lead": "shadow"},
        {"table": "plain"},
        {"table": {"variant": "grid"}},
        {"table": {"wrap": 2}},
        {"table": {"wrap": 1, "extra": 1}},
    ):
        with pytest.raises(ValueError):
            wechat.validate_components(bad)

    styles = wechat.compile_theme(
        "standard",
        components={
            "lead": "bar", "signature": "card", "quote": "card",
            "heading": "bar", "divider": "short", "image": "block",
            "table": {"variant": "plain", "wrap": 1},
        },
    )
    assert "border-left:3px solid" in styles["lead"]
    assert "border:1px solid" in styles["signature"]
    assert "border-radius:6px;" in styles["signature"]
    assert "border:1px solid" in styles["blockquote"]
    assert "border-left:4px solid" in styles["h2"]
    assert "border-top:2px solid" in styles["hr"] and "width:40px;" in styles["hr"]
    assert "display:block;" in styles["img"]
    assert "border:0;" in styles["th"] and "border:0;" in styles["td"]

    # 无组件参数时保持原有槽位输出，避免影响既有单测与回退行为。
    assert wechat.compile_theme("standard") == wechat.compile_theme("standard", base_styles=None)
    with pytest.raises(ValueError):
        wechat.validate_styles({"not-a-slot": "color:red"})
    with pytest.raises(ValueError):
        wechat.validate_styles({"p": "background:url(https://evil.example/x)"})


def test_components_heading_number_image_block_and_table_wrap():
    content = (
        "<h2>第一节</h2><p>正文一。</p>"
        "<h2>第二节</h2><p><img src=\"/a.jpg\" alt=\"图\"></p>"
        "<table><tr><th>项</th><td>值</td></tr></table>"
    )
    result = wechat.render_article(
        "标题", content, "standard",
        components={
            "heading": "number", "image": "block",
            "table": {"variant": "plain", "wrap": 1},
        },
    )
    html = result["html"]
    assert ">01</span>" in html and ">02</span>" in html
    assert "第一节" in html and "第二节" in html
    assert result["components"]["heading"] == "number"
    assert "display:block;" in html
    assert '<section style="overflow-x:auto;">' in html
    assert "border:0;" in html
    # 标题序号默认关闭，不会给普通 h2 加序号
    plain = wechat.render_article("标题", content, "standard")
    assert ">01</span>" not in plain["html"]


def test_duplicate_title_blocks_removed_but_inline_mentions_kept():
    content = (
        "<p>正文。</p><h2>同一标题</h2><p>同一标题</p>"
        "<p>【标题】同一标题</p><p>【导语】同一标题</p>"
        "<blockquote><p>同一标题</p></blockquote>"
        "<p>文中提到同一标题但不是整段。</p><p>无关内容。</p>"
    )
    result = wechat.render_article("同一标题", content, "standard")
    html = result["html"]
    assert result["duplicate_title_removed"] == 5
    assert html.count("同一标题") == 1
    assert "文中提到同一标题但不是整段。" in html
    assert "【标题】" not in html and "【导语】" not in html
    assert "无关内容。" in html
    kept = wechat.render_article("同一标题", content, "standard", dedupe_title=False)
    assert kept["duplicate_title_removed"] == 0
    assert kept["html"].count("同一标题") > 1
