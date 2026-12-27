"""跨断点截图回归工具的纯逻辑单元测试（不启动浏览器）。"""

from __future__ import annotations

import pytest

from tools import visual_regression as vr

pytestmark = pytest.mark.unit


def test_breakpoints_and_pages_cover_required_targets():
    names = [name for name, _width, _height in vr.BREAKPOINTS]
    assert names == ["360", "375", "390", "768", "1024", "1440", "1920"]
    labels = {label for label, _path in vr.STATIC_PAGES}
    assert {"docs", "docs-filter", "search", "recycle", "archive", "scores", "logs",
            "rundown", "publish-styles", "publish-guide", "manage", "api-docs",
            "myinfo", "site", "site-theme", "tags", "tags-rules", "tags-maint",
            "tags-cleanup", "columns", "templates", "templates-bindings",
            "templates-tokens", "templates-type", "api-tokens", "oauth-clients",
            "account-tokens",
            "account-auth", "roles", "roles-users", "review"} <= labels
    with open(vr.__file__, encoding="utf-8") as handle:
        source = handle.read()
    for token in ("docs-edit", "publish-designer", "rundown-edit"):
        assert token in source, "默认走查页面应包含 %s" % token
    parser = vr.build_parser()
    args = parser.parse_args([])
    assert args.threshold == pytest.approx(0.005)
    assert args.pixel_threshold == 16
    assert args.breakpoints == vr.DEFAULT_BREAKPOINTS
    assert not args.update_baseline
    assert parser.parse_args(["--dark"]).dark is True


def test_parse_breakpoints_validates_names():
    picked = vr._parse_breakpoints("360,1440")
    assert [(name, width) for name, width, _height in picked] == [
        ("360", 360), ("1440", 1440)]
    with pytest.raises(SystemExit):
        vr._parse_breakpoints("999")
    with pytest.raises(SystemExit):
        vr._parse_breakpoints(" , ")


def test_image_diff_reports_ratio_and_diff_preview():
    from PIL import Image

    base = Image.new("RGB", (20, 10), (255, 255, 255))
    ratio, preview = vr.image_diff(base, base.copy(), 16)
    assert ratio == 0 and preview is None

    # 单像素变化：占比 1/200，差异图标出变化位置
    changed = base.copy()
    changed.putpixel((0, 0), (0, 0, 0))
    ratio, preview = vr.image_diff(base, changed, 16)
    assert ratio == pytest.approx(1 / 200)
    assert preview is not None and preview.size == base.size

    # 抗锯齿级别的小幅颜色波动不计入变化
    noisy = base.copy()
    noisy.putpixel((0, 0), (250, 250, 250))
    ratio, preview = vr.image_diff(base, noisy, 16)
    assert ratio == 0 and preview is None

    # 尺寸变化直接视为完全变化
    ratio, preview = vr.image_diff(base, Image.new("RGB", (10, 10), (255, 255, 255)), 16)
    assert ratio == 1.0 and preview is None


def test_measure_script_covers_layout_touch_and_mobile_nav():
    for token in ("scrollWidth", "clientWidth", "clipped", "44",
                  "app-mobile-nav", "app-mobile-nav-item"):
        assert token in vr.MEASURE_JS, "测量脚本缺少 %s" % token
    with open(vr.__file__, encoding="utf-8") as handle:
        source = handle.read()
    for token in ("is_mobile", "page.screenshot", "update_baseline", "image_diff",
                  "color_scheme", "dark-baseline"):
        assert token in source


def test_dialog_actions_cover_key_dialogs():
    """关键弹窗/展开态需纳入视觉回归（筛选、规则编辑、令牌范围、授权确认）。"""
    assert {"docs-filter-dialog", "rule-editor-dialog", "api-token-range"} <= set(
        vr.DIALOG_ACTIONS)
    with open(vr.__file__, encoding="utf-8") as handle:
        source = handle.read()
    assert "oauth-authorize" in source and "docFilterModal" in source
    assert "ruleEditor" in source and "docs_mode" in source
