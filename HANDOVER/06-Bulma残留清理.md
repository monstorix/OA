# Bulma 残留清理（分批执行）

> 目标：v2 已整体迁到 Bootstrap 6，但共享脚本与部分样式仍带着 Bulma 时代的类名与选择器。
> 本文记录**精确清单**（只统计 `class="…"`、CSS 选择器、JS 类名字符串，避免把 `<label>` 这类 HTML 标签算进去）、
> 处理顺序与已完成项。日期：2026-11-02。

## 一、精确清单（清理前）

| 位置 | 命中 | 主要类名 | 性质 |
|---|---|---|---|
| `static/doc_edit.js` | **41** | `tag is-medium`、`delete is-small`、`button is-small`、`is-size-7`、`has-text-grey`、`is-light`、`is-active` | **动态生成的 DOM 用 Bulma 类**（记者徽章、标签 chip、修订列表、会话提示）——最大残留源 |
| `static/app.css` | **39** | `.tag`、`.delete`、`.button`、`.is-*`、`.menu-label` | 为上面那支脚本写的**兼容层**（`app.css:682` 起，注释里写明「使 Bulma 可整体移除」） |
| `static/revdiff.css` | 2 | `.box`、`.tag` | 修订差异视图的容器/chip |
| `static/rundown.css` | 13 → **0** | `.modal-card-*`、`.input`、`.tag`、`.select`、`.field` | **全部是死规则**（标记已改 `.dialog`/`form-control`/`badge`）✅ 已删 |
| `static/rundown_print.js` | 1 → **0** | `is-loading` | Bulma 按钮加载态，项目无对应样式 ✅ 已删 |
| `static/tags_list.js` | 1 | `is-editing` | 项目自造的修饰类（非 Bulma），保留 |
| `templates/**` | 0 | — | 模板层已无 Bulma（扫描到的 `is-mid/is-grow/is-wide`、`menu-label` 均为项目自有命名） |

## 二、已完成的第 1 批（串联单）

`rundown.css` 删除 5 段死规则、`rundown_print.js` 去掉 `is-loading`。
依据：逐条核对了实际标记——
- 拣稿浮窗是 `.dialog` + `dialog-body/footer`，不是 Bulma `.modal-card`；
- 「已在单中」是 `<span class="badge theme-success">`，不是 `.tag`；
- 日期控件是 `form-control`，元数据下拉也是 `form-control`，没有 Bulma 的 `.select` 包装。

验证：`regress` 65/65、接线审计 0 处断线、`node --check` 通过。

## 二・五、第 2 批已完成（`doc_edit.js` + `app.css` 兼容层）

- `doc_edit.js` 15 处类名映射：
  - 记者 chip：`tag is-primary/is-link is-light` → `badge theme-primary/theme-secondary`；
    主记改派按钮 `main-pick-btn` 改 `badge`（保留 JS/样式钩子）；
  - 合作记者移除按钮：`button is-small is-light` → `btn-subtle theme-danger btn-sm`；
  - 会话横幅：`notification is-warning sess-banner` → `alert theme-warning sess-banner`；
    两个操作按钮 → `btn-outline theme-secondary btn-sm`；
  - 标签 chip（选中态/候选态）：`tag is-medium/is-light` → `badge theme-secondary`（保留 `tag-cand` 钩子）；
    chip 的 ×：`delete is-small` → `btn-close btn-close-sm`；
  - 文本修饰：`is-size-7/has-text-grey` → `small/fg-3`；`is-flex/is-align-items-center` → `d-flex/align-items-center`。
- `app.css` 删除兼容层整段 **78 行**（`.doc-edit .tag/.delete/.button/.notification/.is-size-7/.has-text-*/.is-flex…`）；
  `.main-pick-btn` 精简为一条 `cursor`；`.doc-meta-list`/`.doc-saving-*` 是项目类，保留。
- `ui_check` 同步更新选择器：`#tagSelBox .tag` → `.badge`、`button.delete` → `button.btn-close`。

验证：`regress` 65/65、`ui_check` 全绿（含「点选标签 → chip 出现 → × 移除」闭环）、接线审计 0 处断线、
截图确认 chip 为 Bootstrap 徽标形态。

## 三、下一批（按影响面排序）

### 第 2 批：`doc_edit.js` + `app.css` 兼容层（41 + 39）

这是目前最大的一块，且**必须脚本与 CSS 同步改**（第 7/8 轮 `.plat-opt`、`.rep-row` 的教训）。
映射方向已定：

| Bulma（脚本里生成） | 替换为 |
|---|---|
| `tag is-medium is-light` / `tag is-primary`（记者、标签 chip） | 项目自有 `doc-chip`（在 `app.css` 用变量定义）+ `badge` 变体 |
| `delete is-small`（chip 上的 ×） | `btn-close btn-close-sm` 或 `<button class="doc-chip-x">` |
| `button is-small is-light/is-danger`（会话/修订弹窗按钮） | `btn-outline theme-secondary btn-sm` / `btn-subtle theme-danger btn-sm` |
| `is-size-7`、`has-text-grey` | `small`、`fg-3` |
| `is-active`（弹窗/面板开合） | **保留**：项目自有开合标记（`.doc-side-col.is-active` 等） |

改完后删除 `app.css` 的兼容层整段（约 90 行），并把 `app.css` 里 `.menu-label` 更名为 `.app-menu-label`（我们自己的类，避免与 Bulma 同名混淆）。

### 第 3 批：`revdiff.css` 的 `.box` / `.tag`

修订差异视图容器改 `card`/`border rounded`，chip 改 `badge`；该样式表本身可缩到十几行。

### 第 4 批：巡检

- 每批完成后跑：`tools/regress.py`（65 项）+ `tools/audit_wiring.py`（选择器）+ `tools/ui_check.py`（行为，
  覆盖标签点选/打印/修订浮层等编辑页交互）；
- 全站再扫一次，确认 `doc_edit.js`、`app.css`、`revdiff.css` 归零；
- 把扫描脚本固化为 `tools/audit_bulma.py`（便于后续新增代码时复查）。

## 四、判据：什么算「还需要清」

- **算**：`class` 属性或 JS 生成字符串里的 Bulma 类名、CSS 里以 Bulma 类名为选择器的规则；
- **不算**：项目自有的 `is-mid/is-grow/is-wide/is-active/rd-*/doc-*/app-*`（只是沿用了 `is-` 前缀，
  与 Bulma 无关）、Bootstrap 自带的 `navbar-brand`、以及 `vendor/` 下的第三方资源。

## 五、第 3 批已完成（打印页记者编辑弹层 + revdiff + menu-label）

### 打印页「记者编辑」弹层（用户反馈）

`docform_edit.js` 自绘的浮层（`rdx-tmodal/rdx-tcard/rdx-tbody/…`，样式由脚本注入
`st.textContent`，连字体都是 "Microsoft YaHei"/SimSun，与全站不一致）改为**全站 `.dialog` 组件**：

- `createElement('div').rdx-tmodal` → `createElement('dialog').dialog` + `showModal()/close()`；
- 结构改 `dialog-header/body/footer`，标题 `dialog-title`，关闭按钮 `btn-close`；
- 已选记者：`rdx-chip/rdx-chipmain` → `badge theme-secondary/theme-primary`；
  移除按钮 `rdx-chipx` → `btn-close btn-close-sm`（**保留 `rdx-chipx` 类名作事件钩子**）；
  「设为主」按钮改 `btn btn-sm border bg-body`；
- 候选按钮：`rdx-cand` → `btn-outline theme-secondary btn-sm`（保留类名钩子）；
- 搜索框：`rdx-q` → `form-control form-control-sm`；
- 脚本注入的 CSS 从 20+ 条压缩到**只剩 `.rdx-tagbtn` 一条**（就地编辑的虚线按钮）。

就地编辑提示 `rdx-nopill/rdx-hintpill` → `badge theme-primary/theme-secondary align-top`。

实测：进入编辑模式 → 点记者单元格 → `dialog[open]` 出现（白底、12px 圆角、标题「调整记者（稿件 #3）」、
chips 1 / 候选 3、确定按钮就位）→ 取消即关；无 JS 异常。

### 其余

- `revdiff.css`：`.rev-list .rev-meta .tag` 为死规则（修订列表身份徽章已是 `badge`），已删；
  其余 `rev-*` 为项目自有类。
- `.menu-label` → `.app-menu-label`（`base_bs6.html` 2 处 + `app.css`）——避免与 Bulma 同名混淆。

### 终态扫描

全站（模板 class / CSS 选择器 / JS 类名字符串）残留仅剩**项目自有命名**：
`is-active`（面板开合）、`is-selected`（平台切换）、`is-mid/is-grow/is-wide`（密度修饰）、
`is-editing`（行编辑标记）、`navbar-brand`（Bootstrap 原生）——Bulma 影响已清零。

### 回归

`regress` 65/65、`ui_check` 全绿（含记者弹层交互之外的编辑页闭环）、接线审计 0 处断线。

## 六、样式框架标准化（对照 Bootstrap 6 官方参考，第 1 批）

依据：getbootstrap.com/llms-full.txt（1.3MB 全文已本地留存核对）。
关键发现：**BS6 原生提供本项目的整套主题类**——`btn-solid/btn-outline/btn-subtle/btn-text` ×
`theme-*`、`badge theme-*`、`badge-subtle`、`alert theme-*`、`fg-1/2/3`、`bg-1/2`、
`theme-inverse`、`theme-reset`，全部由 `--bs-theme-*` 变量驱动，主题色来自
`--bs-primary-base/bg/fg/…` 变量组。

据此完成（`app.css` 722 → 618 行）：

1. **品牌色走标准覆盖点**：`:root` 覆盖 `--bs-primary-base/bg/fg/emphasis/bg-subtle/bg-muted/
   border/focus-ring/contrast`（值为原 `--app-accent #1d5caf` 及其配套浅色）——
   等价于 Sass 的 `$theme-colors` 覆盖，无需重编译；`--app-accent` 变为
   `var(--bs-primary-base)` 的别名。
2. **删除对比度 hack**：原 `.btn-solid.theme-primary/danger/success { --bs-theme-bg: *-600 }`
   三条不再需要（品牌基色 #1d5caf 对白字对比度 ≈ 5.7:1，达 WCAG AA）。
3. **删除 24 组零使用规则**（ASP 期管理页/筛选条遗存）：`app-filter-bar`、`app-selection-bar`、
   `app-section*`、`app-stat*`、`app-group-grid`、`app-module*`、`app-adv-toggle`、`app-toolbar-bar`、
   `.btn-check:checked` 选中态等。
4. **颜色字面量 → BS token**：`hsl(0,0%,45%)` → `--bs-secondary-color`、
   `hsl(221,14%,96/97%)` → `--bs-tertiary-bg`、`hsl(0,0%,92/86%)` → `--bs-border-color`、
   `#eef2f7/#eef1f6/#e6ebf2/#d7dde6/#e3e8ef/#eef2f8/#e8eef7` → 对应 token、
   `#c9d9f0/#f0f5fc` → `--bs-primary-border/bg-subtle`（这些 token 经 `light-dark()` 支持暗色模式）。

实测：`--bs-primary-base = #1d5caf`、实心主题按钮计算底色 `oklch(0.504 0.2016 240)`（即 #1d5caf）、
页面截图核对无版式漂移；regress 65/65、ui_check 全绿。

### chip「末端空白/变形」修复（第 3 项反馈）

诊断（浏览器实测子元素盒模型）：`btn-close btn-close-sm` 是 **20×20 的透明方块**，
而徽标字号只有 12px —— X 字形很小、占位很大，即「末端大空白」；
「主 / 设为主」按钮（`btn btn-sm`）高 32px 与徽标不齐，即「变形」。

修复：弃用 `btn-close`，改**纯文本 ×** + Bootstrap 工具类
（`chip-x border-0 bg-transparent p-0 m-0 lh-1 fw-bold`，颜色继承徽标）；
「主 / 设为主」按钮加 `py-0 px-1 small` 与徽标字号对齐。编辑页标签 chip 同步此方案
（`doc_edit.js`），`ui_check` 选择器同步为 `button.chip-x`。

### 待办（第 2、3 批）

- **第 2 批**：✅ 2026-11-03 已完成——`doc-edit` 页面布局改用 Bootstrap 卡片与工具类，移动端右栏改为 BS6 原生响应式 drawer（详见 07 与 03 第十二轮）。
- **第 3 批**：`rundown.css` 列表/编排段（`.rd-bar/.rd-field/.rd-pick-*` 等）仍可继续用同法重建；
  颜色字面量已统一为 token，剩余是布局结构。

## 六、BS5→BS6 全量迁移审计（按官方 llms-full.txt 迁移章节逐项核对）

| 审计项 | 结果 |
|---|---|
| v5 中缀响应式类（`col-md-8` 等） | 发现 6 处（login/register/findpass），已改 `md:col-8` |
| `.btn-check` 位置 | 编辑页已按 BS6 修正（label 容器 + 嵌套 input）；全站无其它 input 位置用法 |
| `btn-close-white` | 无使用（BS6 已移除，mask 用 currentcolor） |
| `text-muted` | 无使用（BS6 建议 text-body-secondary） |
| `offcanvas` | 无使用（BS6 更名 drawer；项目自绘抽屉同名，见下） |
| `.modal` / `data-bs-toggle="modal"` | 无使用（弹窗统一为 `<dialog class="dialog">`） |
| `data-bs-toggle="dropdown"` | 无使用（BS6 为 menu 组件，项目已有自绘） |
| `--bs-*-transition` 组合 token 覆盖 | 无（BS6 拆分为 -property/-duration/-timing） |
| 断点变更（lg 992→1024、xl 1200→1280、xxl→2xl） | 项目使用的 `sm:/lg:` 前缀语法与 BS6 一致，无硬编码像素断点，无需改动 |
| Popper→Floating UI | bundled JS 已含，无需处理 |

**注意**：BS6 原生新增 `drawer` 组件（data API 与类名 `.drawer`）。项目早期移动导航抽屉
已直接使用该组件（`<dialog class="drawer drawer-end">` + `data-bs-toggle="drawer"`），
`bs_ui.js` 中没有同名自绘实现；编辑页右栏也已于 2026-11-03 迁到原生响应式 drawer。


## 七、UI/UX 修整（2026-11-02，设计原则确立后第一批）

设计原则（用户明确）：非必要不使用自绘实现，优先 Bootstrap 原生组件与工具类；
帮助提示化（页面说明文字 → 统一帮助图标浮层）安排在此轮之后。

| # | 反馈 | 根因与实现 | 实测 |
|---|---|---|---|
| 1 | 登录页全宽拉伸、顶栏重复按钮 | 列宽为 md:col-8（768-1023px 即 8/12 宽）；顶栏未登录按钮与页内引导重复 | 列改 sm:col-10 md:col-6 lg:col-4（卡片 468px@1500）；context 新增 auth_page，账号页顶栏不再渲染注册/登录按钮（顶栏「记者注册」仅剩卡片内 1 处）；register/findpass 同步收窄 |
| 2 | 副导航滚动时背景透明 | 首次修复改用 `--bs-body-bg`，但这是 Bootstrap 5 变量；BS6 中不存在，CSS 变量失效后背景回落为透明 | 改为 BS6 实际存在的 `--bs-bg-1`；同时把 `--bs-secondary-color`/`--bs-tertiary-bg`/`--app-surface-muted` 等 BS5/旧别名分别改为 `--bs-fg-3`/`--bs-bg-3`/`--bs-bg-2` |
| 3 | 主按钮显眼度降低 | 页头动作区按钮都带 `btn-sm`；首次修复写的 `.app-page-actions .btn` 选择器不存在（BS6 按钮基类不是 `.btn`），规则从未生效 | 改为 `.app-page-actions :is(.btn-solid,.btn-outline,.btn-subtle,.btn-text)`，用 BS6 的 `--bs-btn-input-*` 变量还原默认尺寸；实测按钮 38px 高、16px 字号 |
| 4 | 表格斑马纹对比度不足、页面缺呼吸感 | — | 全站列表表格去 table-striped（9 个文件，保留 table-hover）；主区内边距 px-3 sm:px-4 → px-4 sm:px-5；迁移页字段映射表保留 table-bordered（结构性表格） |
| 5 | 用户身份显示 | — | 顶栏改为 用户名 + badge badge-subtle theme-primary 徽章（BS6 原生 subtle 徽章） |

实测（playwright 计算样式）：登录卡片 468px@1500；身份徽章「管理员」；页头按钮 38px/16px；
副导航滚动后背景为不透明 `oklch(0.976 …)`；表格类 table table-hover align-middle mb-0 且无 table-striped；
15 页 JS/4xx 扫描无异常；regress 65/65。

### 第 2/3 批（样式标准化）后续

- 第 2 批：✅ 已完成（编辑页布局与移动端抽屉）。
- 第 3 批：rundown.css 列表/编排段（.rd-bar/.rd-field/.rd-pick-* 等）仍可按同法重建；
  颜色字面量已统一为 token，剩余是布局结构。

## 八、2026-11-03 收尾

- 编辑页布局完成 BS6 化：标题行、编辑器画布、字数条、合作记者、属性元信息、主记者浮层、修改记录、保存遮罩。
- 移动端右栏改用 BS6 原生响应式 `<dialog class="drawer md:drawer drawer-end">`；
  `app.css` 中的 `.doc-panel-fab`、`.doc-panel-backdrop`、`.doc-side-col`、`.doc-saving-box` 等
  Bulma 时期妥协规则已删除；`doc_edit.js` 中的 `.is-active` 抽屉开关与手写 Esc 一并删除。
- 终态：v2 侧 Bulma 类名与为其编写的兼容层已清零；剩余 `doc-*` 仅作编辑器画布与浮层的定位钩子，
  打印纸面 CSS（`rd-*`/`rdx-*`/`pv-*`）为有意例外。
