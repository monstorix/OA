# OA 编发助手扩展（内部使用）

在受支持的编辑器页面侧边栏中检索 OA 稿件、套用编发主题，并将标题与正文插入当前编辑器；当前已实现**公众号编辑器适配器**（`adapters/wechat/`），后续平台按适配器扩展。

## 浏览器兼容

- **Firefox 142 及以上**：`sidebar_action` + `browser.sidebarAction`，清单为 `manifest.json`；支持 `world: "MAIN"` 与 `data_collection_permissions` 声明（`required: ["none"]`）。
- **Chrome / Edge 116 及以上**：`side_panel` + `chrome.sidePanel`，清单为 `manifest.chrome.json`。
- 公共文件为 `panel.html / panel.css / panel.js / background.js / adapters/wechat/*` 及 `icon-*.png`，通过 `globalThis.browser || globalThis.chrome` 兼容两种浏览器。

## 安装与站点地址

正式分发以 OA「内容编发」页面下载的安装包为准。下载时系统会按当前访问地址生成 `host_permissions`，仓库内的清单不包含固定站点或开发地址。

本地调试构建：

```bash
python3 extensions/content-bridge/build.py
```

产物位于 `extensions/content-bridge/dist/`，包括 Firefox/Chrome 加载目录与 Firefox XPI（`content-bridge-firefox.xpi`）。若直接加载构建目录，请在 `manifest.json` 的 `host_permissions` 中补充实际 OA 站点地址，否则扩展无法访问 OA 接口。

Firefox 临时载入：打开 `about:debugging#/runtime/this-firefox`，选择「临时载入附加组件」并选中构建目录或 XPI。正式版 Firefox 仅允许持久安装已签名扩展，当前未接入签名分发；临时载入的扩展重启浏览器后失效。Chrome / Edge：解压 ZIP 或加载构建目录，在扩展管理页启用开发者模式后选择「加载已解压的扩展程序」。

## 使用

1. 准备访问方式（任选其一）：
   - **登录 OA 授权（推荐）**：在扩展「设置」中填写 OA 地址后点击「登录 OA 授权」，浏览器会打开 OA 设备授权页并自动带入授权码；确认「允许授权」后扩展自动续期，无需粘贴令牌，且可在 OA「我的资料 → 已授权应用」随时撤销。
   - **个人访问令牌**：在 OA「我的资料 → 个人访问令牌」自助签发（权限选择「稿件元数据」与「稿件正文」；可见范围随本人身份组实时生效）。
   - 管理员也可在「API 管理」签发服务令牌用于个人调试。
2. 打开受支持的编辑器页面（当前为公众号图文编辑页）并展开扩展侧边栏，点击「设置」，填写 OA 地址并完成授权或填入令牌后保存；首次连接时浏览器会请求访问该 OA 站点的权限，需要允许。若未弹出或误拒绝，重新保存设置即可再次请求。
3. 在侧边栏按标题或状态搜索稿件并选择一篇；稿件列表与稿件库一致，按记录号倒序排列。
4. 选中稿件后进入独立的「稿件工作区」：顶部可返回稿件列表，设置主题；通过「版式与插入 / 段落样式」两个标签切换。
   - 「版式与插入」设置移除段首标记、信息保留度（保留同期声/现场声的职务与姓名，或仅保留正文内容）和内容过滤（导语/同期声/现场声/署名）；
   - 「段落样式」列出可手动套用样式的段落摘要与自动识别结果；选择「基础段落」（正文/导语/同期声/现场声/署名）或主题中配置的关键词块样式即可覆盖该段视觉样式，支持单段或全部恢复自动；每段右侧可取消勾选「输出」将该段从正文中移除（工具栏「全部纳入」可恢复），适合快速删除系统过滤未覆盖的多余段落；
   - 主题、过滤或选项变化时会重新生成排版；失效的手动样式会被自动移除并提示；段落样式覆盖随本次渲染结果写入正文，不改变段首标记清洗范围。
   - 「整篇替换正文」未勾选时，正文插入到编辑器当前光标位置；
   - 勾选后会整篇替换正文，并在覆盖前确认。
5. 点击「插入标题」或「插入正文」。插入前扩展会调用 `POST /api/v1/render` 生成内联样式正文。
   - 标题写入当前可见的 ProseMirror 标题编辑器，不会只改隐藏的 `textarea#title`；
   - 插入正文前需先在正文中点击目标位置；
   - 公众号适配器优先调用官方 `mp_editor_insert_html` / `mp_editor_set_content`；官方接口已发起写入但失败或超时时，只等待并核对正文是否延迟生效，不再自动回退粘贴或 `execCommand`，避免官方写入与回退各插一份造成重复；
   - 仅在官方接口不可用、未发起写入时才使用粘贴事件与 `execCommand('insertHTML')` 回退，且粘贴后再次确认无变化才执行 `execCommand`；不覆盖编辑器外层容器；
   - 插入前会记录当前正文光标；同一稿件、主题与过滤选项的排版结果会缓存复用。
6. 插入后请在编辑器后台确认内容并保存。插入失败时可使用「复制正文」手动粘贴。

## 边界与排障

- 扩展使用 API 令牌（个人访问令牌或服务令牌）访问 OA，令牌保存在当前浏览器的扩展存储中；可在 OA 吊销令牌。
- 图片以占位文字输出，需在编辑器后台重新上传。
- 公众号编辑器的插入接口可能随页面改版变化；扩展会按页面提供的接口尝试插入，失败时回退到粘贴方式。真机验收仍需覆盖当前公众号编辑器版本。
- `POST /api/v1/render` 返回 403：确认请求经过 `/api/v1/` 且携带 `Authorization: Bearer ...`；API 使用 Bearer 鉴权，不依赖浏览器 Cookie。旧路径 `/api/v1/wechat/render` 仍可用但已标记弃用。
- 扩展无法连接且请求根本没有发出：在扩展设置中重新保存，允许浏览器访问 OA 站点；扩展在保存时会请求该站点的 host permission。若仍失败，检查安装包 manifest 的 host_permissions 是否包含实际 OA 站点，以及浏览器扩展站点访问是否被限制。
- 401 且 OA 提示“服务端未收到 Authorization 头”：检查生产环境 Apache 虚拟主机是否设置 `WSGIPassAuthorization On` 并重载；mod_wsgi 默认不把 `Authorization` 头传给 Django。
- 其他 401：确认令牌未吊销、未过期，且包含「稿件元数据」与「稿件正文」权限；个人令牌还需本人账号处于启用状态。
- 插入位置不正确：在正文中点击目标位置后重新执行插入，取消「整篇替换正文」。
- 插入后编辑器工具栏异常：确认扩展为当前版本并刷新编辑器页面；旧版脚本可能覆盖编辑器外层容器。
- 修改 `panel.js` 或 `adapters/wechat/*` 后需重新构建扩展目录并刷新编辑器页面。

## 技术说明

- 面板核心（`panel.html / panel.css / panel.js`）与平台无关；当前平台差异收敛在 `adapters/wechat/`：
  - `content.js`（隔离世界）负责定位标题与正文编辑器、保存选区并转发侧边栏指令；
  - `page-bridge.js`（`world: "MAIN"`）负责调用 `window.__MP_Editor_JSAPI__`。
- 官方 MP Editor JSAPI 当前没有标题接口；标题通过可见标题 ProseMirror 编辑器写入（`execCommand('insertText')`），正文优先调用官方接口。`#title` 只是隐藏同步字段，不作为标题写入目标。
- 消息协议使用 `window.postMessage`，回复限定当前页面 origin；内容脚本只接受来自扩展自身运行时的消息。
- 渲染接口返回经过白名单处理的 HTML；面板在复制前再次过滤脚本节点与事件属性。

## Firefox 内网 HTTP 说明

Firefox 的 Manifest V3 扩展默认 CSP 含有 `upgrade-insecure-requests`，会把扩展页发出的 `http://` 请求自动升级为 `https://`。两套清单显式声明了不含该指令的 `content_security_policy.extension_pages`。
