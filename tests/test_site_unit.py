"""site 组迁入（不连库部分）：登录背景预设、配置自举、品牌图上传与深色判定。"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from core import siteconfig

pytestmark = pytest.mark.unit


def test_login_background_has_default():
    assert siteconfig.PRESET_BACKGROUNDS, "预设背景为空"
    assert "blue" in siteconfig.PRESET_BACKGROUNDS, "缺少天蓝预设"
    assert siteconfig.DEFAULT_PRESET == "blue"
    assert "gradient" in siteconfig.login_bg_css()


def test_site_config_bootstraps_when_file_missing():
    """独立部署自举：无任何配置文件时，首次保存应创建 site.yaml。"""
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "site.yaml"
        assert not cfg.exists(), "前置：目标文件不应存在"
        with override_settings(SITE_CONFIG=cfg):
            siteconfig._CACHE.clear()
            try:
                siteconfig.set_site_values({"name": "自举站点", "score_total": "10"})
                assert cfg.exists(), "首次保存未创建配置文件"
                assert siteconfig.site_name() == "自举站点"
                assert siteconfig.score_total() == 10
                siteconfig.update_site_values("自举站点二", 12)
                assert siteconfig.site_name() == "自举站点二"
                assert siteconfig.score_total() == 12
            finally:
                siteconfig._CACHE.clear()


def test_site_config_accepts_plain_yaml():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "site.yaml"
        cfg.write_text("site:\n  name: 纯 YAML\n  score_total: 6\n", encoding="utf-8")
        with override_settings(SITE_CONFIG=cfg):
            siteconfig._CACHE.clear()
            try:
                assert siteconfig.site_name() == "纯 YAML"
                assert siteconfig.score_total() == 6
            finally:
                siteconfig._CACHE.clear()


def test_site_config_accepts_legacy_asp_shell():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "site.yaml"
        cfg.write_text("'site:\n'   name: 旧注释壳\n'   score_total: 9\n", encoding="utf-8")
        with override_settings(SITE_CONFIG=cfg):
            siteconfig._CACHE.clear()
            try:
                assert siteconfig.site_name() == "旧注释壳"
                assert siteconfig.score_total() == 9
            finally:
                siteconfig._CACHE.clear()


def _temp_config(tmp: str) -> Path:
    cfg = Path(tmp) / "site.yaml"
    src = Path(settings.SITE_CONFIG)
    if src.exists():
        shutil.copy(src, cfg)
    else:
        cfg.write_text(siteconfig.INIT_TEMPLATE, encoding="utf-8")
    return cfg


def test_brand_image_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _temp_config(tmp)
        media = Path(tmp) / "media"
        media.mkdir()
        with override_settings(SITE_CONFIG=cfg, MEDIA_ROOT=str(media)):
            siteconfig._CACHE.clear()
            try:
                png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
                url, err = siteconfig.save_brand_image(
                    SimpleUploadedFile("logo.png", png), "logo"
                )
                assert not err and url.startswith("/media/site/logo-"), (url, err)
                siteconfig.set_site_values({"logo": url, "login_bg": "preset:ink"})
                assert siteconfig.site_logo() == url
                assert "linear-gradient" in siteconfig.login_bg_css()
                bad, err2 = siteconfig.save_brand_image(
                    SimpleUploadedFile("x.txt", b"hello"), "logo"
                )
                assert not bad and "PNG" in err2, err2
            finally:
                siteconfig._CACHE.clear()


def test_svg_logo_validation():
    svg_ok = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
              b'<rect width="10" height="10"/></svg>')
    svg_bad = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>'
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _temp_config(tmp)
        media = Path(tmp) / "media"
        media.mkdir()
        with override_settings(SITE_CONFIG=cfg, MEDIA_ROOT=str(media)):
            siteconfig._CACHE.clear()
            try:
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
            finally:
                siteconfig._CACHE.clear()


def test_login_background_dark_detection():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _temp_config(tmp)
        with override_settings(SITE_CONFIG=cfg):
            siteconfig._CACHE.clear()
            try:
                siteconfig.set_site_values({"login_bg": "preset:ink"})
                assert siteconfig.login_bg_dark(), "墨色预设应视为深色"
                siteconfig.set_site_values({"login_bg": "preset:sky"})
                assert not siteconfig.login_bg_dark(), "晨雾蓝预设应为浅色"
                siteconfig.set_site_values({"login_bg": ""})
                assert not siteconfig.login_bg_dark()
            finally:
                siteconfig._CACHE.clear()
