# OA 微信排版（内部扩展）

在公众号后台侧边栏中搜索 OA 稿件、选择主题、调用 OA 服务端渲染，然后把标题和正文插入当前公众号编辑器。不调用公众号 API、不自动发布、不读取 OA 登录 Cookie。

## 浏览器兼容

- **Firefox（开发/调试默认）**：使用 `sidebar_action` + `browser.sidebarAction`；根目录 `manifest.json` 是 Firefox 清单；需要 Firefox 128+（内容脚本支持 `world: "MAIN"`）。
- **Chrome / Edge**：使用 `side_panel` + `chrome.sidePanel`；清单为 `manifest.chrome.json`；需要 Chrome 111+。
- 公共代码只使用一份 `panel.html / panel.js / page-bridge.js / wechat-content.js / background.js`，通过 `globalThis.browser || globalThis.chrome` 兼容两边。

## 配置 OA 地址

扩展只对清单里的 OA origin 发出请求。默认包含：

```text
http://192.168.1.89/*
http://127.0.0.1/*
http://localhost/*
```

如果实际 OA 使用域名、HTTPS 或其他内网地址，请同步修改：

- Firefox：`manifest.json` 的 `host_permissions`；
- Chrome：`manifest.chrome.json` 的 `host_permissions`。

只保留真实需要的 origin，不要改成 `<all_urls>`。

## Firefox 调试

Firefox 直接加载扩展目录即可：

1. 打开 `about:debugging#/runtime/this-firefox`；
2. 「临时载入附加组件」选择本目录的 `manifest.json`；
3. 点击工具栏「OA 微信排版」按钮，或从侧边栏菜单打开侧边栏；
4. 首次打开填写 OA 地址和 API Token。

> Firefox 正式版不信任自签名 XPI；长期使用需按内部策略选择：
> - Firefox ESR/开发者版关闭签名要求并安装构建出的 XPI；
> - 或走内部 Mozilla 签名/策略分发；
> - 调试阶段使用临时载入即可，重启浏览器后需重载。

构建 Firefox 目录与 XPI：

```bash
python3 extensions/wechat-bridge/build.py
# 产物：
# extensions/wechat-bridge/dist/firefox/          （加载目录）
# extensions/wechat-bridge/dist/wechat-bridge-firefox.xpi
```

## Chrome / Edge

```bash
python3 extensions/wechat-bridge/build.py
# 加载 extensions/wechat-bridge/dist/chrome/
```

本地自签名 CRX（不上扩展商店）：

```bash
# 首次生成 key/crx；.pem 是私钥，不要提交或外发
google-chrome --pack-extension="$(pwd)/extensions/wechat-bridge/dist/chrome" --no-message-box

# 以后使用同一把 key 升级，扩展 ID 保持不变
google-chrome --pack-extension="$(pwd)/extensions/wechat-bridge/dist/chrome" \
  --pack-extension-key="$(pwd)/extensions/wechat-bridge/dist/chrome.pem" --no-message-box
```

## 使用

1. 在 OA「API 管理」签发 token：
   - scope 选择 `docs.read` + `docs.text`；
   - 按需设置 `data_scope` 限制可见稿件；
   - 复制明文 token。
2. 打开公众号后台文章编辑页，打开扩展侧边栏，填写 OA 地址与 token，保存连接。
3. 在侧边栏搜索稿件，选择一篇；
4. 选择主题、段首标记剥离、可选内容过滤（导语/同期声/现场声/署名）；
   - **整篇替换正文**默认关闭：点「插入正文」会在公众号正文当前光标处插入；
   - 勾选「整篇替换正文」后才会整篇覆盖，并先弹确认；
5. 点击「插入标题」或「插入正文」，扩展调用 `POST /api/v1/wechat/render` 后写入当前公众号编辑页；
   - 侧边栏顶部会显示公众号编辑器连接状态（官方接口或粘贴模式、正文是否已有内容），可在「检测」处刷新；
   - 插入正文前先在公众号正文中点击目标位置；
   - 优先通过 `page-bridge.js` 调用微信官方 `window.__MP_Editor_JSAPI__`：
     `mp_editor_get_isready` / `mp_editor_get_content`（状态与整篇替换前确认）、
     `mp_editor_insert_html`（光标插入）/ `mp_editor_set_content`（整篇替换）；
   - 官方接口不可用时降级为模拟粘贴（`ClipboardEvent`）和 `execCommand('insertHTML')`，**不再直接覆盖编辑区 `innerHTML`**，避免把工具栏等外层 DOM 一起清掉；
   - 相同稿件/主题/过滤的渲染结果会缓存复用，切换选项不会重复请求；
6. 若插入失败，使用「复制正文」后手动粘贴；仍需在公众号后台自行保存/发布。

## 边界

- 扩展不读取 OA 登录 Cookie，token 存 `chrome.storage.local` 不同步；可在 OA 吊销 token。
- 公众号没有稳定公开的编辑器写入 API；写入优先依赖微信官方 MP Editor JSAPI（`window.__MP_Editor_JSAPI__`），旧版编辑器或接口变化时降级为 ProseMirror 粘贴事件；页面改版时可能需要更新 content script。
- 只操作正文编辑区，绝不整体重写 `#js_editor` 等外层容器，避免破坏编辑器工具栏。
- 图片仍以占位提示，需在公众号后台重新上传；不自动搬运内网图片。
- 不自动保存、不自动发布。
- 修改 `panel.js` / `page-bridge.js` / `wechat-content.js` 后需重新构建扩展目录（Firefox 加载目录会直接读取源文件）。

## 常见问题

- **POST /api/v1/wechat/render 返回 403 CSRF / Origin checking failed**：
  - API v1 使用 Bearer token，`api_endpoint` 已统一 `csrf_exempt`；扩展的 `moz-extension://...` / `chrome-extension://...` origin 是随安装变化的，不应添加到 `CSRF_TRUSTED_ORIGINS`。
  - 确认 OA 已更新到包含该修复的版本并重启；若仍报错，检查请求是否确实走 `/api/v1/...` 且带 `Authorization: Bearer ...`。
- **401 / Token 无效**：在 OA「API 管理」确认 token 未吊销、未过期，且包含 `docs.read` + `docs.text`。
- **插入位置不在光标处**：先在公众号正文中点击目标位置，再点扩展里的「插入正文」；不要勾选「整篇替换正文」。若提示“请先点击要插入的位置”，说明页面选区已丢失。
- **插入后公众号工具栏消失 / 页面错乱**：确认扩展版本为 2.1.0+，且已重新加载扩展并刷新公众号页面；旧版脚本会用 `innerHTML` 覆盖 `#js_editor` 外层容器，2.1.0 已改为只通过官方 MP Editor JSAPI 或 ProseMirror 粘贴事件写入正文。
- **官方接口不可用**：新版公众号编辑器的 `window.__MP_Editor_JSAPI__` 仅在新版 ProseMirror 编辑器就绪后可用；若 `isNew=false` 或调用失败，扩展会自动退回粘贴事件。可在公众号页面控制台检查 `typeof window.__MP_Editor_JSAPI__`，并确认 `page-bridge.js` 已注入。
