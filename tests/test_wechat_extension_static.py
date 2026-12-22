"""内部内容编发扩展（OA 编发助手）的静态契约：清单、面板结构与脚本约定。"""

from __future__ import annotations

import json
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(ROOT, "extensions", "content-bridge")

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
    assert firefox["name"] == "OA 编发助手" and chrome["name"] == "OA 编发助手"
    assert "公众号" not in firefox["name"]
    gecko = firefox["browser_specific_settings"]["gecko"]
    assert gecko["strict_min_version"] == "142.0"
    assert gecko["id"] == "oa-content-bridge@internal.local"
    # 名称/面板标题中立；平台限定只出现在描述与适配器中
    for manifest in (firefox, chrome):
        assert manifest["action"]["default_title"] == "OA 编发助手"
    assert firefox["sidebar_action"]["default_title"] == "OA 编发助手"
    assert "受支持的编辑器" in firefox["description"]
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
        assert scripts[0]["js"] == ["adapters/wechat/page-bridge.js"] and scripts[0]["world"] == "MAIN"
        assert scripts[1]["js"] == ["adapters/wechat/content.js"]


def test_panel_markup_is_accessible_and_uses_hidden_attribute():
    html = _read("panel.html")
    assert "<title>OA 编发助手</title>" in html
    assert "<h1>OA 编发助手</h1>" in html
    assert "公众号" not in html
    assert 'aria-controls="settingsBox"' in html
    assert 'id="setupWarning" hidden' in html
    assert 'id="pager" hidden' in html
    assert 'role="list"' not in html and 'role="listitem"' not in html
    assert 'class="hidden"' not in html
    assert 'id="panelVersion"' in html
    for name in ("panel.css", "panel.js"):
        assert name in html


def test_extension_splits_platform_adapter():
    firefox = _manifest("manifest.json")
    scripts = [item["js"][0] for item in firefox["content_scripts"]]
    assert scripts == ["adapters/wechat/page-bridge.js", "adapters/wechat/content.js"]
    assert os.path.isfile(os.path.join(EXT, "adapters", "wechat", "content.js"))
    assert os.path.isfile(os.path.join(EXT, "adapters", "wechat", "page-bridge.js"))
    js = _read("panel.js")
    assert "公众号编辑器" not in js
    assert "mp.weixin.qq.com" in js  # 仍校验不要误填发布平台地址
    assert "/api/v1/wechat/" not in js


def test_panel_supports_oauth_device_login():
    html = _read("panel.html")
    js = _read("panel.js")
    assert 'id="oauthLogin"' in html and "登录 OA 授权" in html
    assert "/oauth/device_authorization" in js
    assert "/oauth/token" in js
    assert "urn:ietf:params:oauth:grant-type:device_code" in js
    assert "refresh_token" in js
    assert "refreshOAuthToken" in js and "loginWithOAuth" in js
    assert "oa-content-bridge" in js


def test_panel_oauth_persists_base_url_and_guards_refresh():
    html = _read("panel.html")
    js = _read("panel.js")
    # 授权前先把站点地址落盘并清空旧令牌，避免授权成功后业务 API 被 hasSettings 拦截。
    assert "state.settings = {\n        baseUrl: base, token: '', refreshToken: '', accessExpiresAt: 0, authMode: 'oauth'" in js
    assert js.index("baseUrl: base, token: ''") < js.index("'/oauth/device_authorization'")
    assert "state.oauthRefreshPromise" in js and "performRefreshOAuthToken" in js
    assert "clearOAuthState" in js
    assert "state.oauthBusy" in js and "els.oauthLogin.disabled = true" in js
    assert "removeAttribute('aria-busy')" in js
    assert 'id="settingsConn"' in html and 'id="oauthLogout"' in html
    assert "renderConnectionStatus" in js and "updateSetupWarning" in js
    # 首次安装仅保存站点地址时不再与令牌/权限错误混淆。
    assert "已保存站点地址" in js


def test_panel_preview_paragraph_local_update_and_workspace_persistence():
    html = _read("panel.html")
    js = _read("panel.js")
    css = _read("panel.css")
    assert 'id="previewBox" hidden' in html
    assert 'id="previewFrame"' in html and 'sandbox=""' in html
    assert 'id="togglePreview"' in html
    assert "togglePreview" in js and "els.previewFrame.srcdoc" in js
    assert ".preview-panel" in css and ".preview-frame" in css
    assert "scheduleRenderSelected" in js and "state.renderTimer" in js
    assert "updateParagraphRow" in js and "data-block-id" in js
    assert "oaWechatWorkspace" in js and "saveWorkspaceState" in js and "loadWorkspaceState" in js
    assert "window.confirm" in js and "已取消替换正文" in js
    assert "aria-busy" in js
    assert "state.paragraphSignature" in js


def test_panel_prioritizes_customized_paragraph_styles_and_quick_chips():
    html = _read("panel.html")
    js = _read("panel.js")
    css = _read("panel.css")
    assert 'id="stylePalette"' in html and 'id="styleChips"' in html
    assert 'id="styleSearch"' in html and 'id="styleHint"' in html
    assert "styleIsCustomized" in js and "orderedStyleCatalog" in js
    assert "addGroup('已定制样式'" in js and "addGroup('基础样式'" in js
    assert "renderStyleChips" in js and "setActiveStyle" in js and "applyActiveStyle" in js
    assert "style-chip--active" in js and "style-chip--custom" in js
    assert "paragraph-list--picking" in js
    assert "stylePalette" in js and "styleSearch" in js and "styleFilter" in js
    assert "item.customized" in js
    assert "closest('select, option, button, input, label')" in js
    assert "已将「" in js and "套用到段落 #" in js
    assert ".style-chips" in css and ".style-chip--active" in css
    assert ".paragraph-list--picking" in css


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
    assert "/api/v1/themes" in js and "/api/v1/render" in js
    assert "activeEditorTab" in js and "activeWechatTab" not in js


def test_manifests_declare_data_collection_and_icons():
    firefox = _manifest("manifest.json")
    chrome = _manifest("manifest.chrome.json")
    gecko = firefox["browser_specific_settings"]["gecko"]
    # 2025-11 起 Firefox 新扩展要求声明数据收集；本扩展只连用户自填 OA。
    assert gecko["data_collection_permissions"]["required"] == ["none"]
    for manifest in (firefox, chrome):
        assert manifest["icons"]["16"] == "icon-16.png"
        assert manifest["icons"]["128"] == "icon-128.png"
        assert manifest["action"]["default_icon"]["16"] == "icon-16.png"
    assert firefox["sidebar_action"]["default_icon"] == "icon-32.png"
    for size in (16, 32, 48, 96, 128):
        path = os.path.join(EXT, "icon-%d.png" % size)
        assert os.path.isfile(path) and os.path.getsize(path) > 0, path


def test_content_script_only_writes_real_editor_and_uses_official_api():
    content = _read(os.path.join("adapters", "wechat", "content.js"))
    bridge = _read(os.path.join("adapters", "wechat", "page-bridge.js"))
    assert "node.innerHTML =" not in content and "node.innerHTML=" not in content
    # 清理 HTML 取纯文本改用 DOMParser，避免 innerHTML 赋值触发 lint 警告与资源加载。
    assert "new DOMParser().parseFromString" in content
    assert ".innerHTML =" not in content and ".innerHTML=" not in content
    assert "mp_editor_insert_html" in bridge
    assert "mp_editor_set_content" in bridge
    assert "mp_editor_get_content" in bridge
    assert "mp_editor_get_isready" in bridge
    # 外层编辑器容器绝不能作为写入目标
    assert "el.id === 'js_editor'" in content


def test_title_insert_targets_visible_prosemirror_editor():
    content = _read(os.path.join("adapters", "wechat", "content.js"))
    # 新版公众号标题是独立的 ProseMirror 编辑器；隐藏的 textarea#title 只是同步字段。
    assert "findTitleEditor" in content
    assert "title-editor__input" in content
    assert "#js_title_main" in content
    assert ".js_title_main" in content
    assert "findTitleTarget" in content
    assert "titleTextOf" in content
    assert "doc.execCommand('insertText'" in content
    # 不能再用 #title 的 value 作为写入成功的唯一依据。
    assert "result.titleSet = setTitle(titleTarget" in content


def test_panel_separates_workspace_settings_and_uses_oa_surface_tokens():
    html = _read("panel.html")
    css = _read("panel.css")
    assert 'id="workspaceView"' in html
    assert 'id="settingsBox" hidden' in html
    assert 'id="selectedBox" hidden' in html
    assert 'id="listStatus"' in html
    assert 'id="resultCount"' in html
    # 设置不再常驻工作区，检测条与列表、插入区分离
    assert html.index('id="editorState"') < html.index('id="workspaceView"')
    assert html.index('id="workspaceView"') < html.index('id="settingsBox"')
    assert '#1d5caf' in css and '#e8eff9' in css
    assert '--app-navbar-gradient' in css


def test_panel_requests_descending_docs_and_guards_double_insert():
    js = _read("panel.js")
    content = _read(os.path.join("adapters", "wechat", "content.js"))
    bridge = _read(os.path.join("adapters", "wechat", "page-bridge.js"))
    assert "params.append('sort', 'id')" in js
    assert "params.append('dir', 'desc')" in js
    assert "params.append('page_size', '30')" in js
    # 点击插入后先置 busy，再等待渲染，防止并发发送两次插入指令
    assert "if (state.inserting) { return; }\n    state.inserting = true;" in js
    assert "bodyInsertBusy" in content
    assert "insertChanged" in content and "replaceChanged" in content
    assert "waitForEditorChange" in content
    assert "officialUncertain" in content
    assert "result.invoked || result.timeout || result.uncertain" in content
    assert "invoked: true" in bridge and "invoked: false" in bridge
    assert "pasteLate" in content and "replacePasteLate" in content
    assert "after !== before, changed: after !== before, prevented: prevented" not in content


def test_panel_exposes_marker_info_retention_option():
    html = _read("panel.html")
    js = _read("panel.js")
    assert 'id="infoMode"' in html
    assert "信息保留度" in html
    assert "保留职务/姓名" in html and "仅保留正文内容" in html
    assert "els.infoMode" in js
    assert "params.append('info_mode'" in js
    assert "syncInfoModeState" in js
    assert "els.infoMode.disabled" in js
    # 扩展包资源变化需提升版本号，避免 AMO 同版本重复提交/回取旧签名。
    assert _manifest("manifest.json")["version"] == _manifest("manifest.chrome.json")["version"] == "3.6.1"


def test_panel_article_workspace_and_paragraph_style_controls():
    html = _read("panel.html")
    js = _read("panel.js")
    css = _read("panel.css")
    assert 'id="listView"' in html and 'id="backToList"' in html
    assert 'id="tabLayout"' in html and 'id="tabParagraphs"' in html
    assert 'role="tablist"' in html and 'aria-controls="panelParagraphs"' in html
    assert 'id="panelLayout"' in html and 'id="panelParagraphs"' in html
    assert 'aria-labelledby="tabParagraphs" hidden' in html
    assert 'id="paragraphList"' in html and 'id="resetBlockStyles"' in html
    assert 'id="restoreExcluded"' in html
    assert 'id="manualStyleCount"' in html
    assert ".article-view" in css and ".paragraph-item" in css and ".article-tabs" in css
    assert ".paragraph-item--hidden" in css and ".paragraph-toggle" in css
    for token in (
        "blockStylesPayload", "blockStylesKey", "reconcileOverrides",
        "renderParagraphs", "setBlockStyle", "resetAllBlockStyles",
        "excludedBlocksPayload", "excludedBlocksKey", "setBlockIncluded",
        "restoreAllExcluded", "params.append('exclude_blocks'",
        "hidden_block_count", "paragraph-item--hidden", "badge-excluded",
        "setActiveTab", "closeArticle", "params.append('block_styles'",
        "style_catalog", "manual_style_count", "select.setAttribute('aria-label'",
    ):
        assert token in js, "panel.js 缺少段落样式/输出控制能力：%s" % token
    # 覆盖与排除项纳入渲染缓存键，避免切段样式/输出后命中旧 HTML
    assert "blockStylesKey()" in js and "excludedBlocksKey()" in js
    # 返回列表与两标签切换事件
    assert "els.backToList.addEventListener" in js
    assert "setActiveTab('paragraphs')" in js
