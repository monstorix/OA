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
    assert "blue" in siteconfig.PRESET_BACKGROUNDS, "缺少天蓝预设"
    assert siteconfig.DEFAULT_PRESET == "blue"
    assert "gradient" in siteconfig._bg_css(""), "空配置应回退默认渐变"


def test_login_background_dark_detection():
    """深色判定是纯函数，不依赖数据库。"""
    assert siteconfig._bg_dark("preset:ink"), "墨色预设应视为深色"
    assert not siteconfig._bg_dark("preset:sky"), "晨雾蓝预设应为浅色"
    assert not siteconfig._bg_dark("")
    assert siteconfig._bg_dark("/media/site/bg.png"), "图片背景统一按偏暗处理"


def test_brand_image_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "media"
        media.mkdir()
        with override_settings(MEDIA_ROOT=str(media)):
            png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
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
