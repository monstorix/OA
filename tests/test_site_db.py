"""站点设置 DB 存储（独立 PG 测试库；默认不跑）。

    pytest -m integration tests/test_site_db.py
"""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from core import siteconfig
from core.models import SiteSetting

pytestmark = pytest.mark.integration

ALL_KEYS = list(siteconfig.KEY_MAP.values())


@pytest.fixture(autouse=True)
def _clear_site_cache():
    siteconfig.bust_site_cache()
    yield
    siteconfig.bust_site_cache()


def _rows() -> dict[str, str]:
    return dict(
        SiteSetting.objects.filter(setting_key__in=ALL_KEYS).values_list(
            "setting_key", "setting_value"
        )
    )


def test_defaults_when_table_empty(db):
    assert siteconfig.site_name() == siteconfig.DEFAULT_SITE_NAME
    assert siteconfig.score_total() == siteconfig.DEFAULT_SCORE_TOTAL
    assert siteconfig.site_logo() == ""
    assert siteconfig.site_theme() == ""
    assert siteconfig.login_bg_value() == ""
    assert siteconfig.login_bg_css().startswith("#")


def test_set_and_read_roundtrip(db):
    siteconfig.set_site_values({
        "name": "测试站点",
        "score_total": "20",
        "logo": "/media/site/logo.png",
        "theme": "ink",
        "login_bg": "preset:ink",
    })
    assert siteconfig.site_name() == "测试站点"
    assert siteconfig.score_total() == 20
    assert siteconfig.site_logo() == "/media/site/logo.png"
    assert siteconfig.site_theme() == "ink"
    assert siteconfig.login_bg_value() == "preset:ink"
    assert siteconfig.login_bg_dark(), "墨色预设应视为深色"
    assert _rows()["site_name"] == "测试站点"


def test_empty_value_does_not_fall_back(db):
    siteconfig.set_site_values({"logo": "/media/site/old.png", "login_bg": "preset:ink"})
    assert siteconfig.site_logo() == "/media/site/old.png"

    siteconfig.set_site_values({"logo": "", "login_bg": ""})
    assert siteconfig.site_logo() == "", "清空 Logo 后不应回退旧值"
    assert siteconfig.login_bg_value() == ""
    assert not siteconfig.login_bg_dark()
    assert siteconfig.login_bg_css() == (
        siteconfig.PRESET_BACKGROUNDS[siteconfig.DEFAULT_PRESET][1]
    )


def test_invalid_score_falls_back(db):
    for raw in ("0", "101", "abc", ""):
        siteconfig.set_site_values({"score_total": raw})
        assert siteconfig.score_total() == siteconfig.DEFAULT_SCORE_TOTAL
    siteconfig.set_site_values({"score_total": "100"})
    assert siteconfig.score_total() == 100


def test_set_site_values_rejects_unknown_and_too_long(db):
    with pytest.raises(ValueError):
        siteconfig.set_site_values({"unknown": "x"})
    with pytest.raises(ValueError):
        siteconfig.set_site_values({"name": "x" * (siteconfig.MAX_VALUE_LENGTH + 1)})


def test_brand_image_roundtrip(db, tmp_path):
    import base64

    media = tmp_path / "media"
    media.mkdir()
    with override_settings(MEDIA_ROOT=str(media)):
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
            "+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        url, err = siteconfig.save_brand_image(
            SimpleUploadedFile("logo.png", png), "logo"
        )
        assert not err, err
        siteconfig.set_site_values({"logo": url, "login_bg": "preset:ink"})
        assert siteconfig.site_logo() == url
        assert siteconfig.login_bg_dark()


def _write(path, text: str) -> str:
    path.write_text(text, encoding="utf-8")
    return str(path)


PLAIN_YAML = """site:
  name: 导入站点
  score_total: 9
  logo: /media/site/old.png
"""

LEGACY_SHELL = """'site:
'   name: 旧壳站点
'   score_total: 12
'   theme: ink
"""


def test_import_dry_run_does_not_write(db, tmp_path):
    source = _write(tmp_path / "site.yaml", PLAIN_YAML)
    out = StringIO()
    call_command("siteconfig_import", "--file", source, "--dry-run", stdout=out)
    assert "dry-run" in out.getvalue()
    assert "未写库" in out.getvalue()
    assert _rows() == {}, "dry-run 不应写库"

    with pytest.raises(CommandError):
        call_command("siteconfig_import", "--file", source, "--dry-run", "--commit")


def test_import_commit_and_idempotent(db, tmp_path):
    source = _write(tmp_path / "site.yaml", PLAIN_YAML)
    call_command("siteconfig_import", "--file", source, "--commit", stdout=StringIO())
    rows = _rows()
    assert rows["site_name"] == "导入站点"
    assert rows["site_score_total"] == "9"
    assert rows["site_logo"] == "/media/site/old.png"

    # 人工改过数据库后再次导入：已有键必须保留
    SiteSetting.objects.filter(setting_key="site_name").update(setting_value="线上名称")
    siteconfig.bust_site_cache()
    out = StringIO()
    call_command("siteconfig_import", "--file", source, "--commit", stdout=out)
    assert "保留" in out.getvalue()
    assert _rows()["site_name"] == "线上名称", "重复导入不应覆盖已有值"


def test_import_accepts_legacy_shell(db, tmp_path):
    source = _write(tmp_path / "site.yaml", LEGACY_SHELL)
    call_command("siteconfig_import", "--file", source, "--commit", stdout=StringIO())
    assert siteconfig.site_name() == "旧壳站点"
    assert siteconfig.score_total() == 12
    assert siteconfig.site_theme() == "ink"
