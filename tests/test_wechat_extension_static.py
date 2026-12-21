"""内部公众号排版扩展的静态契约：清单、面板结构与脚本约定。"""

from __future__ import annotations

import json
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(ROOT, "extensions", "wechat-bridge")

pytestmark = pytest.mark.unit


def _read(name: str) -> str:
    with open(os.path.join(EXT, name), encoding="utf-8") as fh:
        return fh.read()


def _manifest(name: str) -> dict:
    return json.loads(_read(name))


def test_manifests_declare_versions_and_minimum_browsers():
    firefox = _manifest("manifest.json")
    chrome = _manifest("manifest.chrome.json")
    assert firefox["version"] == chrome["version"]
    gecko = firefox["browser_specific_settings"]["gecko"]
    assert gecko["strict_min_version"] == "128.0"
    assert chrome["minimum_chrome_version"] == "116"
    # 站点地址由 OA 下载时按当前访问地址注入，仓库清单不写死开发/生产地址。
    for manifest in (firefox, chrome):
        assert manifest["host_permissions"] == []
        assert manifest["optional_host_permissions"] == ["http://*/*", "https://*/*"]
        # Firefox MV3 默认 CSP 含 upgrade-insecure-requests，会把内网 HTTP
        # 请求强制升级成 HTTPS；必须显式声明不含该指令的扩展页 CSP。
        csp = manifest["content_security_policy"]["extension_pages"]
        assert "upgrade-insecure-requests" not in csp
        assert "script-src 'self'" in csp
        scripts = manifest["content_scripts"]
        assert scripts[0]["js"] == ["page-bridge.js"] and scripts[0]["world"] == "MAIN"
        assert scripts[1]["js"] == ["wechat-content.js"]


def test_panel_markup_is_accessible_and_uses_hidden_attribute():
    html = _read("panel.html")
    assert 'aria-controls="settingsBox"' in html
    assert 'id="setupWarning" hidden' in html
    assert 'id="pager" hidden' in html
    assert 'role="list"' not in html and 'role="listitem"' not in html
    assert 'class="hidden"' not in html
    assert 'id="panelVersion"' in html
    for name in ("panel.css", "panel.js"):
        assert name in html


def test_panel_script_avoids_inline_styles_and_legacy_state_classes():
    js = _read("panel.js")
    assert ".style.padding" not in js
    assert "role', 'listitem'" not in js and 'role="listitem"' not in js
    assert "is-active" not in js and "is-ok" not in js and "is-warn" not in js
    assert "doc-item--selected" in js
    assert "editor-state--" in js
    assert "aria-pressed" in js
    assert "rendering" not in js
    assert "permissions.request" in js and "optional_host_permissions" in _manifest("manifest.json")
    assert "ensureOriginPermission" in js


def test_content_script_only_writes_real_editor_and_uses_official_api():
    content = _read("wechat-content.js")
    bridge = _read("page-bridge.js")
    assert "node.innerHTML =" not in content and "node.innerHTML=" not in content
    assert "mp_editor_insert_html" in bridge
    assert "mp_editor_set_content" in bridge
    assert "mp_editor_get_content" in bridge
    assert "mp_editor_get_isready" in bridge
    # 外层编辑器容器绝不能作为写入目标
    assert "el.id === 'js_editor'" in content
