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
