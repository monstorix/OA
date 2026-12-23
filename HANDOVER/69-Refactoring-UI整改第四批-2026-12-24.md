# 69-Refactoring UI 整改第四批：跨断点走查、截图回归与设计门禁（2026-12-24）

> 注（后续复审修订）：本文档中主区 `max-width: 1440px` 与设置页 `1120px` 的约束已在
> `70-Refactoring-UI复审与第五批修复-2026-12-24.md` 中撤销，统一为全宽 + `1.5rem` 页面边距；
> 其余设计令牌与回归工具结论仍然有效。

按 `65-Refactoring-UI设计复审报告` 的路线，完成第四批（验证与防回归）。

## 一、跨断点视觉走查

- 目标断点：`360×800`、`375×812`、`390×844`、`768×1024`、`1024×768`、`1440×900`、`1920×1080`。
- 走查页面：稿件库、稿件检索、编发主题列表、安装指引、主题设计器、我的资料、站点设置；所有页面同时检查移动端底部核心导航。
- 走查方式：静态核对全局/页面 CSS 的断点规则与模板结构，并用新增的真实浏览器脚本把下列检查固化为可重复执行的门禁。当前工作环境未安装 playwright / Chromium，因此真实浏览器截图需在已安装依赖的环境执行；静态走查与单元测试已完成。

### 走查发现与修复

1. **移动端二级导航吸顶偏移**
   - `static/app.css` 在 `@media (width < 576px)` 将 `.app-subnav` 的 `top` 写成 `3.2rem`，小于主栏实际最小高度 `--app-navbar-h: 3.4rem`，窄屏滚动时二级导航会压住主栏下缘 3.2px。
   - 修复：移除该覆盖，二级导航统一使用 `top: var(--app-navbar-h, 3.4rem)`。
2. **移动端触控目标补全**
   - `@media (pointer: coarse)` 原先只覆盖按钮、表单控件、芯片等；补全 `.btn-close`、`.menu-item`、`.app-subnav .nav-link`、`.app-settings-nav .nav-link`、`.app-perm-nav .nav-link`，统一 `min-height: 44px`，关闭按钮补 `min-width: 44px`。
3. **API 说明页内联样式收敛**
   - `templates/core/api_docs.html` 存在 `radial-gradient` 背景、`.7rem` 超小字号和 7 处页面私有圆角。
   - 修复：背景改为纯色 `var(--bs-bg-body)`；`.7rem` 改为 `var(--ui-font-xs, .75rem)`；圆角迁移到 `--ui-radius-*` / `--bs-radius-*`。
4. **全局与剩余样式圆角令牌化**
   - `static/app.css` 中 `.4rem/.35rem/.75rem/.6rem/.5rem/.2rem/.15rem/.65rem/.55rem` 等散落圆角改为 `--ui-radius-*` / `--bs-radius-*`；`static/revdiff.css` 的 `4px` 改为 `--ui-radius-sm`。
   - 不改变组件整体形态，只消除不同页面的「圆角私有值」。
5. **残留空状态迁移**
   - 将以下页面迁移到 `templates/partials/empty_state.html`：检索页（初始态与无结果态）、模板工作台表单类型列表、标签库、智能归类规则、稿件记录页、服务令牌列表、OAuth 应用列表。
   - 403/404/500 品牌错误页保留独立错误卡片与 `h1`，不纳入空状态组件门禁。

### 断点契约

- `<576px`：移动底部核心导航（3 个高频业务入口 +「我的」）、二级导航横向滚动、粗指针 44px 触控目标。
- `<768px`：页头动作区整行、筛选控件收进 dialog、列表 `md:table-stacked` 卡片化、设计器画布优先、安装指引单列。
- `>=768px`：列表表头吸顶（容器宽度满足时）、页面动作区不收缩、指引下载区双列。
- `>=1024px`：编辑页一屏工作台、指引左侧主流程 + 右侧连接设置、设计器三栏壳层、设置/表单侧栏 `sticky`。
- `>=1536px`：稿件列表恢复次要列显示。
- 所有宽度：主内容最大宽度 `1440px`（设置/表单页 `1120px`），页面不应出现横向溢出（由 `tools/visual_regression.py` 逐页检查）。

## 二、截图回归工具

新增 `tools/visual_regression.py`（真实浏览器，依赖 playwright + Pillow）：

- 默认断点：`360,375,390,768,1024,1440,1920`；默认页面：`docs`、`search`、`publish-styles`、`publish-guide`、`publish-designer`、`myinfo`、`site`。
- 每个断点/页面执行：
  - 页面横向溢出检查（`scrollWidth - clientWidth`）；
  - 被裁切到视口外的可见元素检查（忽略横向滚动容器与隐藏 dialog）；
  - 粗指针断点（`<768px`）下主要操作控件 44px 触控高度检查；
  - 移动底部导航显隐、固定定位、高度与入口数量检查；
  - HTTP 状态、登录重定向、未捕获 JS 异常检查；
  - 截图保存到 `.screenshots/visual/current/`，与 `baseline/` 做像素对比，超阈值输出 `diff/` 差异图。
- 首次运行（或 `--update-baseline`）自动建立基线；基线目录与现有 `.screenshots/` 一样已被 `.gitignore` 忽略。
- 缺少 playwright 或 Pillow 时打印安装提示并以 0 退出，不阻塞本地开发；`tests/test_scripts_live.py` 已注册 `tools/visual_regression.py`，无 playwright 时按既有约定 skip。

常用命令：

```bash
python3 tools/visual_regression.py
python3 tools/visual_regression.py --update-baseline
python3 tools/visual_regression.py --breakpoints 360,390,1440
python3 tools/visual_regression.py --pages docs,publish-guide --threshold 0.01
pytest -m e2e   # 需要 playwright + chromium + 可访问测试库
```

新增 `tests/test_visual_regression.py` 覆盖断点/页面清单、参数校验、Pillow 像素差异比例与差异图生成、测量脚本关键断言。

## 三、设计门禁补充

在 `tests/test_frontend_bs6.py` 新增/扩展静态门禁：

1. **字号下限**：扫描全部 `static/*.css` 与模板内联 `<style>`，禁止 `<0.75rem` 或 `<12px` 的 `font-size`。
2. **圆角令牌**：扫描全部 `static/*.css` 与模板内联 `<style>`（打印页与 IE 提示页例外），`border-radius` 只允许 `0`、`inherit`、`50%`、`--ui-radius-*` / `--bs-radius-*` 令牌或 BS6 输入框圆角变量。
3. **纯色主题**：检查 `core/themes.py` 五套主题说明色、`core/siteconfig.py` 登录背景预设全部以 `#` 开头；CSS 与模板内联样式禁止 `linear-gradient` / `radial-gradient`。
4. **移动导航与断点**：检查 `base_bs6.html` 底部导航接线、`app.css` 移动断点/安全区/最大宽度/触控/减少动效/焦点环规则，并禁止二级导航写死小于主栏高度的 `top: 3.2rem`。
5. **空状态统一**：内容页必须引用 `partials/empty_state.html`，禁止残留 `card card-body text-center py-5`。
6. **安装指引文案分层**：`PKCE`、`JSAPI`、`manage.py oauthclient`、`oauth/device_authorization`、`about:debugging` 等技术术语必须存在于 `guide.html`，但不得出现在折叠块之外的主流程。
7. 同步更新既有圆角断言（徽标圆角改为 `var(--ui-radius-lg)`）；安装指引签名状态文案断言改为当前任务语言（「Firefox 版会自动申请签名」「Firefox 当前提供未签名版本」）。

## 四、评审清单落地

- 更新 `HANDOVER/07-设计系统.md`：
  - 「主导航视觉」改为纯色主题与移动端底部导航说明；
  - 「新页面检查清单」更新为空状态片段、字号/圆角令牌、触控与跨断点要求；
  - 新增「Refactoring UI 九维评审清单（设计/代码评审必查）」：设计人格、视觉层级、排版、颜色、间距圆角、组件上下文、响应式、可访问性、文案，并注明由静态门禁与截图回归共同约束。

## 五、验证

- 前端静态门禁 + 视觉回归单元测试 + 主题单元测试：`43 passed`。
- 变动页面集成/布局测试：`71 passed`（`-m "integration or unit"`，realdata 用例按标记未选）。
- 全量 `unit + integration`（排除本机 `config/amo.toml` 权限相关的扩展打包用例）：`651 passed, 1 skipped`，其中 129 个 `realdata/e2e/ops` 用例按项目默认标记未执行。
- 当前环境无 playwright / Chromium，真实浏览器截图与 `pytest -m e2e` 未在本机执行；在具备依赖的环境中首次运行 `tools/visual_regression.py` 会生成基线，后续按基线做像素回归。

## 六、后续

- 在测试机/部署前环境安装 playwright + chromium 后执行一次 `python3 tools/visual_regression.py --update-baseline`，把基线留给后续 UI 变更做像素对比。
- 按团队评审流程执行 `HANDOVER/07-设计系统.md` 中的 Refactoring UI 九维清单。
