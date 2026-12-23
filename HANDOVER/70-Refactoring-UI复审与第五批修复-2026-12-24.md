# 70-Refactoring UI 复审与第五批修复（2026-12-24）

根据反馈对第四批后的界面再次做真实浏览器复审，覆盖跨断点视觉走查、编辑页、列表页边距与阅读距离、筛选控件、站点设置边距、主题强调色，并修正回归工具本身。

## 一、复审方式

- 临时环境安装 Playwright（npm/npx 获取 Chromium）后，用真实浏览器（Chromium headless）覆盖
  `360×800 / 375×812 / 390×844 / 768×1024 / 1024×768 / 1440×900 / 1920×1080` 七个断点。
- 走查页面扩展到 **46 个业务/公共页面**，共 322 次页面加载，覆盖：
  - 稿件：稿件库（含筛选态）、回收站、存储池（含日期模式）、新建、编辑、历史；
  - 检索：结果页、初始空页；
  - 内容编发：主题列表、安装指引、主题设计器；
  - 个人与设置：我的资料、服务令牌、授权管理、站点设置各 tab（基础/配色/Logo/登录背景/扩展签名）；
  - 管理：标签库/智能归类/维护/清理、模板工作台/令牌手册/列配置、计分、串联单列表与编排、用户列表/新建/编辑、角色、审核流程、管理概览、API 令牌/OAuth 应用、系统日志、API 文档；
  - 公共页：登录、注册、找回密码。
- 逐页程序测量：横向溢出、裁切元素、页头/列表头/工具栏是否重叠或异常折行、按钮多行、粗指针 44px 触控高度、移动底部导航、主区边距与最大宽度、主题强调色实际计算值。
- 另运行 `tools/a11y_audit.py` 与 `tools/visual_regression.py` 做对比度与截图回归。

## 二、反馈逐项结论与修复

### 1. 编辑页布局未覆盖

- `docs/form.html` 在 <576px 时右下角「稿件面板」悬浮按钮为 `position-fixed bottom-0 m-3`，且 `z-index: var(--bs-z-fixed)=1020` 低于移动底部导航（1024）；实测被底栏完全遮挡，无法打开右栏抽屉。
- 修复（`static/app.css`）：移动端 `.doc-edit .doc-panel-toggle` 抬到 `bottom: calc(4.25rem + env(safe-area-inset-bottom)) !important`，`z-index: 1025`。实测 360/390 下按钮位于底栏上方 16px，点击可正常打开「稿件面板」抽屉。
- 编辑页高度计算从 `13.5rem` 调整为 `14rem`，与新的主区上下 padding 对齐；`docs-edit` 与 `rundown-edit` 已纳入截图回归默认页面集。

### 2. 列表页边距与空间被压缩

- 根因有两处：
  1. `.app-main` 的 `max-width: 1440px` 把宽屏内容容器封顶在 1408px，导致列表的 `@container (>=1536px / >=1700px)` 标签与次要列分档在 1920 屏也永远无法触发；此前为解决挤压/阅读距离做的分档与列宽预算随之失效。
  2. 主区沿用 BS6 的 `py-4 px-4 sm:px-5`：BS6 间距刻度下实际只有 **12px/16px**（不是 BS5 的 1.5rem/3rem），桌面显示过于贴边。
- 修复（`templates/base_bs6.html`、`static/app.css`）：
  - 移除主区 `max-width: 1440px` 及居中限制，工作台/列表恢复全宽；
  - 主区边距改由 `.app-main` 统一控制：`<768px` 为 `1.25rem 1rem`，`>=768px` 为 `1.5rem`；
  - 实测 1920 下稿件库主区宽 1920、内容宽 1872，容器分档恢复（标题列 1496px、标签节点显示更完整）；1440/1024 下无横向溢出与重叠。

### 3. 筛选器等控件挤压回退

- 系统日志页日期筛选：`label + input + 至 + input` 作为独立 flex 子项参与收缩，1440 下也会被压成「日期 + 起始输入」一行、结束输入单独掉到下一行，属于错位折行。
- 修复：
  - 新增 `.app-toolbar-range` / `.app-toolbar-range-fields` 分组，并把 `.app-toolbar-main > :not(.app-toolbar-search)` 设为 `flex-shrink: 0`，保证日期区间作为整体换行、内部不被压裂；
  - 系统日志、存储池日期表单统一接入该分组；390px 下日期组整行等分且无溢出。
  - API 管理页四段状态筛选（有效/已吊销/已过期/全部）在 360px 下总宽 361px 被裁切；新增 `.app-filter-group`，窄屏四段等分整行，360/375/390 实测 `overflow=0`。

### 4. 管理页面-站点设置边距偏大

- 根因：`.app-main:has(> .app-settings-layout) { max-width: 1120px }` 让我的资料/站点设置比其他页面多出两侧留白（1920 屏上下左右额外居中）。
- 修复：删除该特殊宽度限制；实测站点设置与稿件库在 1440/1920 下主区宽度与 `padding: 1.5rem` 完全一致，配色 tab 的预览条也从 1024px 恢复为与其他页面一致的可用宽度。

### 5. 强调色未应用到副导航、按钮等区域

- 根因：第二批把默认「墨蓝」导航改为 `#243b53`，但主题 `primary` 仍保留旧亮蓝 `#1d5caf`；导致顶栏是墨蓝，副导航激活态、按钮、筛选选中态仍是另一套亮蓝。站点配色页的预览按钮还叠加了「白底 + 白色文字（contrast=#fff）」的白底白字问题。
- 修复：
  - `core/themes.py`：`blue` 主色对齐导航纯色 `#243b53`（含 fg/emphasis/subtle/muted/border/ring），`ink` 主色对齐 `#1f2937`；其余浅色导航主题保留同色系主色。
  - `static/app.css`：`:root` 的 `--bs-primary-*` 回退值同步为 `#243b53` 系列；`publish_guide.css` / `publish_designer.css` 的 `--pg-accent` / `--ds-accent` 回退值与 IE 提示页品牌色同步。
  - 副导航激活态、实心/描边按钮、`btn-check` 选中态、焦点环、移动底部导航统一随 `--bs-primary-*` 变化；实测默认墨蓝下 `navBg = primary = 副导航激活文字 = 主按钮背景 = rgb(36, 59, 83)`，`?theme=ink` 下为 `rgb(31, 41, 55)`。
  - 顶栏主按钮（登录/上传）在导航底色与主色同源后改为「白底胶囊 + 主色文字」；站点配色预览按钮改为白底 + `site_theme_spec.primary` 文字并带浅边框，实测可见且随主题变化；文案「预设渐变」修正为「预设纯色」。

## 三、回归工具修复与增强

- 修复四个浏览器脚本（`tools/visual_regression.py`、`tools/a11y_audit.py`、`tools/ui_check.py`、`tools/ux_probe.py`）仍写 `session["uid"]` 导致全部被重定向登录页的问题：统一改用 `core.auth.populate_session`。
- 四个脚本的本地 `runserver` 统一加 `--insecure`，避免 `DEBUG=False` 环境下 CSS/JS 404 导致走查失真。
- 修复 `visual_regression` 在 full-page 截图后再测量导致 Chromium 重置粗指针模拟（44px 被误判 38px）的问题：改为**先测量再截图**。
- `visual_regression.py` 默认页面集扩展到 14 个：稿件库、稿件库筛选态、稿件编辑、检索、日志、主题列表、安装指引、主题设计器、我的资料、站点设置、站点配色、标签库、API 令牌、串联单编排；单元测试同步断言。
- 实际执行 `tools/visual_regression.py`：14 个页面 × 7 个断点全部通过；首次生成基线，第二次执行像素对比通过；`tools/a11y_audit.py` 17 个页面共 400+ 组合全部 ≥4.5:1，无名称图标按钮 0 个。

## 四、门禁与文档同步

- `tests/test_frontend_bs6.py`：
  - 移除旧 `max-width: 1440px` 断言，改为断言 `padding: 1.25rem 1rem`、不存在 1440/1120 主区封顶；
  - 断言移动端编辑页面板开关的底部偏移与 `z-index: 1025`；
  - 断言工具栏日期分组、`.app-filter-group`、站点配色预览按钮主色文字；
  - 断言深色导航主题 `blue/ink` 的 `primary == gradient`。
- `HANDOVER/07-设计系统.md`：同步主色/对比度、响应式主区宽度策略（工作台/列表不设 max-width，阅读页自身限宽）。
- 在 `HANDOVER/69` 顶部标注第四批的主区 max-width 结论已被本文档取代。

## 五、验证结果

- 针对性测试（前端门禁/视觉回归单元/主题/站点/编发/工具门禁）：`52 passed, 16 deselected`。
- 全量 `unit + integration`：`651 passed, 1 skipped, 129 deselected`（排除 `tests/test_wechat_pages_integration.py::test_extension_download_is_packaged_and_patches_host_permissions`，为本机 `config/amo.toml` 权限问题）。
- `tools/visual_regression.py`：14 页面 × 7 断点通过（基线生成 + 二次像素对比）。
- `tools/a11y_audit.py`：页面审计与色板审计均 0 项低于 4.5:1；无名称图标按钮 0 个。
