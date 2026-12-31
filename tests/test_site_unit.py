"""site 组迁入（不连库部分）：登录背景预设、品牌图上传与深色判定。

需要数据库的读写用例见 `tests/test_site_db.py`（integration）。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from core import siteconfig

pytestmark = pytest.mark.unit


def test_login_background_has_default():
    assert siteconfig.PRESET_BACKGROUNDS, "预设背景为空"
    assert "blue" in siteconfig.PRESET_BACKGROUNDS, "缺少默认墨蓝预设"
    assert siteconfig.DEFAULT_PRESET == "blue"
    assert siteconfig._bg_css("").startswith("#"), "空配置应回退默认纯色背景"


def test_login_background_dark_detection():
    """深色判定是纯函数，不依赖数据库。"""
    assert siteconfig._bg_dark("preset:ink"), "墨色预设应视为深色"
    assert siteconfig._bg_dark("preset:azure"), "深天蓝预设应视为深色"
    assert siteconfig._bg_dark("preset:pine"), "松青预设应视为深色"
    assert not siteconfig._bg_dark("preset:sky"), "晨雾蓝预设应为浅色"
    assert not siteconfig._bg_dark("preset:lilac"), "藕荷预设应为浅色"
    assert not siteconfig._bg_dark("")
    assert siteconfig._bg_dark("/media/site/bg.png"), "图片背景统一按偏暗处理"


def test_mobile_nav_prefers_core_entries_and_falls_back():
    from core.context_processors import _mobile_nav_items

    def item(name, label, icon="bi-dot", url=None, active=False):
        return {"name": name, "label": label, "icon": icon,
                "url": url or "/%s/" % name, "active": active}

    sections = [{"items": [
        item("docs_list", "稿件库", active=True),
        item("scores", "稿件计分"),
        item("doc_search", "稿件检索"),
        item("publish_guide", "内容编发"),
    ]}]
    nav = _mobile_nav_items(sections, "docs_list")
    assert [row["label"] for row in nav] == ["稿件库", "稿件检索", "内容编发", "我的"]
    assert nav[0]["active"] and not nav[3]["active"]

    limited = _mobile_nav_items([{"items": [item("scores", "稿件计分")]}], "myinfo")
    assert [row["label"] for row in limited] == ["稿件计分", "我的"]
    assert limited[-1]["active"]


def test_brand_image_roundtrip():
    import base64

    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
        "+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        with override_settings(MEDIA_ROOT=str(media)):
            url, err = siteconfig.save_brand_image(
                SimpleUploadedFile("logo.png", png), "logo"
            )
            assert not err and url.startswith("/media/site/logo-"), (url, err)
            saved = media / "site" / Path(url).name
            assert saved.is_file(), "上传图片未落盘"

            bad, err2 = siteconfig.save_brand_image(
                SimpleUploadedFile("x.txt", b"hello"), "logo"
            )
            assert not bad and "PNG" in err2, err2

            broken, broken_err = siteconfig.save_brand_image(
                SimpleUploadedFile("broken.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32), "logo"
            )
            assert not broken and "PNG" in broken_err, broken_err

            siteconfig.drop_brand_image(url)
            assert not saved.exists(), "旧品牌图未删除"


def test_svg_logo_validation():
    svg_ok = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
              b'<rect width="10" height="10"/></svg>')
    svg_bad = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>'
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        with override_settings(MEDIA_ROOT=str(media)):
            url, err = siteconfig.save_brand_image(
                SimpleUploadedFile("logo.svg", svg_ok), "logo", allow_svg=True
            )
            assert not err and url.endswith(".svg"), (url, err)

            bad_url, bad_err = siteconfig.save_brand_image(
                SimpleUploadedFile("logo.svg", svg_bad), "logo", allow_svg=True
            )
            assert not bad_url and "不允许" in bad_err, bad_err

            bg_url, bg_err = siteconfig.save_brand_image(
                SimpleUploadedFile("bg.svg", svg_ok), "login-bg"
            )
            assert not bg_url and "PNG" in bg_err, bg_err


def test_svg_sanitizer_blocks_events_and_external_references():
    bad_svgs = [
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect onload = "alert(1)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><g><circle onmouseover="x()"/></g></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)"><text>x</text></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect style="fill:url(http://evil.example/a)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(//evil.example/x)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg xmlns="http://www.w3.org/2000/svg">&xxe;</svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div>x</div></foreignObject></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><image href="data:image/png;base64,AAAA"/></svg>',
    ]
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        with override_settings(MEDIA_ROOT=str(media)):
            for payload in bad_svgs:
                url, err = siteconfig.save_brand_image(
                    SimpleUploadedFile("logo.svg", payload), "logo", allow_svg=True
                )
                assert not url and err, payload

            good = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                    b'<defs><linearGradient id="g"><stop offset="0" stop-color="#000"/></linearGradient></defs>'
                    b'<rect width="10" height="10" fill="url(#g)"/></svg>')
            url, err = siteconfig.save_brand_image(
                SimpleUploadedFile("logo.svg", good), "logo", allow_svg=True
            )
            assert url and not err, err
            saved = media / "site" / url.rsplit("/", 1)[-1]
            assert saved.is_file() and b"linearGradient" in saved.read_bytes()


def test_nav_ia_four_domains_and_subpage_folding():
    from core.context_processors import NAV_SECTIONS

    by_key = {sec["key"]: sec for sec in NAV_SECTIONS}
    assert list(by_key) == ["content", "resources", "governance", "system"]
    assert [by_key[k]["label"] for k in by_key] == [
        "内容生产", "内容资源", "组织流程", "系统集成"]
    assert [it[0] for it in by_key["content"]["items"]] == [
        "docs_list", "doc_search", "scores", "rd_list", "publish_guide"]
    assert [it[0] for it in by_key["resources"]["items"]] == [
        "tags_list", "columns_list", "templates", "publish_styles", "archive_view"]
    assert [it[0] for it in by_key["governance"]["items"]] == [
        "user_list", "roles_page", "review_flows"]
    assert [it[0] for it in by_key["system"]["items"]] == [
        "manage_home", "site_settings", "api_tokens"]
    manage = next(it for it in by_key["system"]["items"] if it[0] == "manage_home")
    assert "system_logs" in manage[3]


def test_mobile_nav_puts_rundown_before_publish_when_available():
    from core.context_processors import _mobile_nav_items

    def item(name, label):
        return {"name": name, "label": label, "icon": "bi-dot",
                "url": "/%s/" % name, "active": False}

    sections = [{"items": [
        item("docs_list", "稿件库"), item("doc_search", "稿件检索"),
        item("scores", "稿件计分"), item("rd_list", "节目单"),
        item("publish_guide", "内容编发"),
    ]}]
    nav = _mobile_nav_items(sections, "docs_list")
    assert [row["label"] for row in nav] == ["稿件库", "稿件检索", "节目单", "我的"]
