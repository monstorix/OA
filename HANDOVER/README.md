# OA 迁移项目 HANDOVER

- 更新时间：2026-11-03
- 仓库：`/home/monstorix/Git/OA`
- 分支：`feature/django-v2`
- 当前提交：`4e0624c`（编辑页侧栏间距与移动端抽屉贴边修正）
- 新栈目录：`v2/`（Django 5.2 + Python 3.14）
- 数据库：与旧 ASP 站共用的 MariaDB 旧库，零建表、零迁移

## 一句话状态

**模块迁移与 Bootstrap 6 重构均已完成**：全部 24 个模板统一 `extends "base_bs6.html"`，v2 侧不再引用 Bulma / Lucide / `ui.js` / `base.html` / `pagination.html` / `app_nav.js`（后三者已删除）。稿件编辑页已迁移并完成布局收敛：右栏改用 BS6 原生响应式 drawer，自绘抽屉/遮罩/开关 JS 已删除；WangEditor、修订记录、编辑锁、冲突对照、打印下载等既有逻辑保持不变。桌面静态栏与移动端抽屉均已在真实浏览器中验收。⚠ 旧 ASP 站仍在使用的 `css/bulma.min.css`、`css/site.css`、`js/ui.js`、`js/DocEdit.js`、`vendor/lucide` 位于仓库根目录，由 `STATICFILES_DIRS` 暴露给 v2，**当前不能删除**（详见 03 文档「共享资产」一节）。

## 三大任务

| 任务 | 目标 | 当前状态 |
| --- | --- | --- |
| 1. 模块迁移 | 对照旧 ASP 功能做规范 Python 实现，避免功能损失，同时去掉旧 ASP 维护包袱 | **完成** |
| 2. UX 复盘 | 梳理信息架构、页面骨架、按钮层级与三条核心工作流的不合理之处 | 复盘报告完成，P0/P1 结构改造大部分已实施 |
| 3. 前端重构 | 用 Bootstrap 6 标准组件替代 Bulma 与早期自定义组件 | **完成**（含编辑页；v2 侧零旧资产引用） |

详细拆解见：

- [01-任务与进度.md](./01-任务与进度.md)
- [02-架构与约定.md](./02-架构与约定.md)
- [03-验证与后续.md](./03-验证与后续.md)
- [07-设计系统.md](./07-设计系统.md)（当前与后续页面必须遵守的 Bootstrap 6 组件规范）

## 现有专题报告

- [UX复盘与重构建议.md](../UX复盘与重构建议.md)
  - 旧站入口盘点、信息架构问题、四种页面原型、标签/审播单/串联单工作流、优先级建议。
- [前端框架迁移可行性报告.md](../前端框架迁移可行性报告.md)
  - Foundation / Bootstrap / 保留 Bulma 的对比、迁移路径与风险。
- Bootstrap 6 官方 LLM 参考：`https://getbootstrap.com/llms-full.txt`

这两份报告已纳入版本库，位于仓库根目录。

## 新会话快速启动

```bash
cd /home/monstorix/Git/OA/v2

# 基础检查
python3 manage.py check
node --check static/bs_ui.js

# 启动开发服务
python3 manage.py runserver 127.0.0.1:8802
```

数据库连接优先读 `MYSQL_*` 环境变量；否则读 `/opt/axonasp/config/axonasp.toml` 的 `[g3db]` 段。仓库不保存数据库口令。

## 本轮（2026-11-03 第十一轮）要点 — 帮助文字收敛（第一批）

- **串联单编排页**：基本信息卡/条目区/拣选弹层的三段技术式说明收进页头「?」弹层（四步：基本信息 → 加条目 → 排序与删除 → 保存），时长写法改到输入框 `title`；页面少两行说明，表格上移。
- **顺带修双层边框**：条目表格从「card 里再套 table-card」改为 `.table-responsive` + `.app-table`。
- **工具**：`ui_check` 的帮助弹层断言已参数化（审播单 / 串联单编排各 2 项）；`ux_probe` 新增编辑页截图与几何测量。
- **验证**：`regress` 72/72；`ui_check` 全绿（36 项断言）。

## 本轮（2026-11-03 第十轮）要点 — 工具栏层级 + 帮助弹层范例

- **审播单选择页三层→两层**：页头只留「从稿件库选择 + 帮助」；搜索/高筛/模板/已选/生成挤在一行；表格直接接在工具条后，不再多一层列表标题行。
- **计分页去重**：月份不再同时有「输入框+筛选」和「上月/下月」两套，只保留分段切换，`m` 改隐藏字段；高度约少 90px。
- **帮助入口范例**（设计系统 3.12）：页头主操作旁一个纯图标「?」，弹层里放「××怎么用」四步说明；审播单已按此把常驻段落收进去。
- **实测坑位**：工具条右侧簇超过 2 个控件时，flex 收缩会把最后一个按钮挤到第二行。
- **排期已列**：帮助文字全局收敛的页面清单与优先级见 03 文档「排期」一节（rundown 编辑页最重）。
- **验证**：`regress` 72/72；`ui_check` 全绿（新增帮助弹层 2 项，共 34 项）。

## 本轮（2026-11-03 第九轮）要点 — 列表信息密度与状态徽标

- **串联单页头瘦身**：前一日/今天/后一日 + 日期选择器 + 计数/排序全部进 `.app-list-head`，页头只留 3 个动作；列表为空时日期导航仍在。
- **检索结果页补齐**：改用同稿件库的 `.app-list` + `.app-table`（之前还是卡片包表格 + 单独一行排序），标题/标签/状态/操作与列表页一致。
- **计分页月份切换**收进 `.app-list-head`，与表格同一条左缘。
- **「已审/未审」不是标准徽标（真 bug）**：`.badge-subtle` 在 BS6 里只是修饰类，单独用没有内距/圆角/字号——计分页与迁移页共 7 处渲染成了彩色文字；已统一为 `badge badge-subtle theme-*` 并补图标。
- **验证**：`regress` 72/72；`ui_check` 全绿；`ux_probe` 现覆盖 9 个列表页（含检索结果），390px 横向溢出全部 0px。

## 本轮（2026-11-03 第八轮）要点 — 列表页版式统一

- **新建一套数据列表版式**：`.app-list`（标题行：标题 + 计数 + 右侧动作）+ `.table-responsive` + `.app-table`（**无外框**，表头浅底 + 行分隔线）。取代了「`.card` 里套 `.table-card`」的双层框，表格与页头左缘对齐。适用范围：稿件库、审播单选择、计分、串联单、标签、用户、模板清单。
- **复选框对齐**：新增 `.col-check`（固定列宽、无左右内距、居中），`.check` 改 `display:block;margin:auto`，表头 `vertical-align:middle`——BS6 的 `.check` 没有 `vertical-align`，`thead` 又是 `bottom`，不处理就对不齐。
- **单元格不再拥挤**：徽标改 `.app-cell-tags`（`gap`）成组排列，动态底色徽标统一 `.app-badge-tint`（深字）；计分页标签补图标与文字色；行内按钮只留图标时补 `title`/`aria-label`。
- **模板页瘦身**：去掉大卡片与 `table-card`，改成扁平列表（窄屏 `md:table-stacked` 变块状卡片）；栏目字典从「卡片 + 折叠」压成一条横向面板（chips + 行内新增）。
- **窄屏策略**：次要列 `d-none md:d-table-cell`、标题列窄屏放行换行、窄屏收窄单元格内距、计分表 `md:table-stacked`。8 个列表页在 390px 下横向溢出均为 0px。
- **新工具**：`tools/bs6_lookup.py`（查本地 BS6 CSS，替代 shell 扫 min.css）、`tools/ux_probe.py`（8 页截图 + 几何断言）。
- **坑位**：dev server 的 stdout 不能接 `PIPE` 又不读——缓冲区写满后服务端阻塞在 write 上，表现为「从第 N 个页面开始永远加载不完」。
- **验证**：`regress` 72/72；`ui_check` 全绿（新增 4 项列表版式断言）；`ux_probe` 8 页×2 尺寸截图核对。

## 本轮（2026-11-03 第七轮）要点 — 双账号协作走查自动化

- **双账号冲突走查不再靠人工**：`regress` 新增 `collab` 组（两个签名会话）：编辑锁双向可见 → 编辑页出现「他人正在编辑」横幅 → 他人先保存后用过期 `baseVer` 提交 → 冲突页且**不误写**（ver 不动、正文不变）→ `forceVer` 覆盖保存（ver+1、写入修订）→ 保存后锁释放（0 行残留）。
- **浏览器层同链路验证**：`ui_check` 新增 6 项——锁横幅出现与消失（心跳驱动）、过期保存进冲突页、差异对照已渲染（`#confDiff`）、覆盖保存回列表且 ver=3、无 JS 异常。
- **坑位两个**（写入 03 文档）：playwright sync API 会让本线程处于「异步上下文」，浏览器启动后再用同步 ORM 必须 `DJANGO_ALLOW_ASYNC_UNSAFE=1`；锁横幅的增删由 `docs_collab.js` 的 `renderOthers()` 完成，外部自行 `fetch` 心跳不会刷新 UI——现已在脚本末尾暴露 `window.docCollabTick`。
- **全局 404 补齐验收**：品牌页早已存在，但只在 `DEBUG=False` 生效；新增 `override_settings(DEBUG=False)` 回归断言。
- **首页文案对齐最终状态**：「迁移进度」→「迁移状态」，删掉「进行中 / 待单独迁移：稿件编辑页」等过期描述。
- **验证**：`manage.py check` 无问题；`regress` **72/72**；`ui_check` 全绿（28 项断言）；12 个业务 JS `node --check` 全部通过。

## 本轮（2026-11-03 第六轮）要点 — 设计系统收敛与编辑页收尾

- **主导航**：恢复旧站 `install.css` 的天蓝渐变；主栏文字/图标/徽标/登录按钮统一白色对比色；资料与退出图标默认透明底，消除浅色方块。
- **编辑页**：标题行、编辑器画布与字数条、合作记者勾选列表、属性元信息、主记者改派浮层、修改记录弹窗、保存遮罩全部改用 Bootstrap 6 卡片/工具类/原生 dialog。
- **移动端右栏**：改为 BS6 原生响应式 `<dialog class="drawer md:drawer drawer-end">`——`<768px` 为右侧抽屉，`≥768px` 自动静态栏；删除 `#panelBackdrop`、`.is-active` 与手写开关/Esc JS；悬浮按钮用 Bootstrap 工具类组合；保存遮罩只保留半透明底色与 z-index。
- **BS6 抽屉坑位**（详见 [07-设计系统.md](./07-设计系统.md)）：
  - 方向类必须写无前缀 `drawer-end`，`md:drawer` 只负责响应式静态化；
  - 静态化规则会被后方基础 `.drawer` 规则按同级优先级覆盖，需显式清阴影/圆角并恢复 `overflow:visible`；
  - `--bs-drawer-inset` 必须带单位（`0px`），否则最大高度 `calc()` 失效、抽屉会超出视口；
  - 窄屏 `scrollbar-gutter: stable` 会预留 15px 槽位，导致抽屉无法贴住右边缘。
- **侧栏对齐**：去掉卡片 `mb-3` 与 `drawer-body` gap 的叠加；侧栏填满列宽，右缘与页头按钮对齐。
- **验证**：`manage.py check` 无问题；`regress` 65/65；`ui_check` 全绿（新增“桌面静态栏宽度”“移动端抽屉贴边且不超出视口”断言）；接线审计 0 处断线。

## 本轮（2026-11-02 第五轮）要点 — 外观与逻辑

- **两级导航**：主栏（分组，点击即进入）+ 组内子栏（sticky，图标 + 文字，1 次点击切页）。
  结构集中在 `core/context_processors.py` 的 `NAV_SECTIONS`，按角色过滤。
- **检索页**：主搜索框独占一行 + 范围分段按钮 + 高级筛选 `collapse`（有生效条件时自动展开）+ 已生效条件 chips。
- **批量条**吸底（`#boBar`），长列表滚动时仍可操作。
- 工具栏模式约定见 `03-验证与后续.md` 第九轮表格；第十轮已把 `app-toolbar` 模式铺到标签库 / 用户列表 / 计分页 / 审播单选择页（主行 = 搜索 + 高级筛选按钮 + 条件 chips，折叠区 = 其余筛选项）。

## 本轮（2026-11-02 第四轮）要点 — P2 结构整理

- 抽出 `core/common.py`（`to_int`/`is_editor`/`user_exists`/`parse_date`/`parse_ids`/`SAFE_FILENAME`…）
  与 `core/http_utils.py`（附件响应/docx/xlsx/zip），消除 7 份重复实现与 5 处不一致的下载头；
  顺带修正 `score_views` 的角色口径漂移。
- `docs_views.py` 拆除为 `docs_edit` / `docs_list` / `docs_export`；
  `rundown_views.py` 拆除为 `rd_common`（常量+助手）/ `rd_list` / `rd_edit` / `rd_export`。
- **运维入口已 CLI 化**：`manage.py install`（安装向导）、`manage.py migrate_guide`（旧库迁入引导）。
- 管理概览含「版本与运行环境」只读卡片；IE/旧 EdgeHTML 由 `LegacyBrowserMiddleware` 就地提示。
- 新增 **`v2/tools/ui_check.py`**（playwright 行为级检查，14 项：平台切换、记者搜索、标签点选/移除、打印输出、docx 下载请求、修订浮层、移动端抽屉，另扫 15 个页面的 JS 异常）。
- 新增 **`v2/tools/regress.py`**（57 项回归基线，写操作自清理）：页面 20 项、编辑页契约、
  匿名拦截、稿件全链路 9 项、串联单导出 3 项、串联单写流程 12 项、公共函数契约 5 项、附件响应、keepalive、模板列表。
  **任何结构改动后先跑它**（`python3 tools/regress.py`，失败退出码 1）。

## 本轮（2026-11-02 第三轮）要点

- 修 **批量挂接标签** 断线（`tagid` 从未提交）；编辑页标签指派经端到端验证正常。
- **去 ASP 妥协**：`keepalive` 改原生；`.doc`（HTML 伪装）全部改 `python-docx` 生成真 `.docx`；
  编辑页脚本/CSS 收入 v2（`doc_edit.js`、`revdiff.*`、`vendor/dmp`、`vendor/wangeditor`），
  以便旧 ASP 实现迁到单独分支后 v2 仍自包含。
- **编辑页右栏改造**：删除「发布」卡，打印/下载并入页头；右栏为 作者 / 属性（含提交·审核·编号）/ 标签。
- **按钮对比度**：实心按钮压到 `*-600`；列表行内操作改 `btn-subtle`。
- 详见 [03-验证与后续.md](./03-验证与后续.md) 的「ASP 妥协项盘点」。

## 最关键的下一步

1. ✅ 编辑页已迁 `base_bs6.html`，脚本契约（全部 DOM id）保持不变。
2. ✅ `docform/print.html` 已改用 `bs_ui.js`。
3. ✅ 浏览器验收完成：桌面静态栏（342px、右缘与页头按钮对齐）与移动端原生响应式抽屉（390×844 满宽贴边、关闭按钮/Esc 可收）、编辑器加载、修改记录浮层（含 Esc 关闭）、标签点选与移除、`keepalive` 心跳无 4xx、无 JS 异常。
4. ✅ 已删除 v2 自有旧资产（`base.html`、`partials/pagination.html`、`static/app_nav.js`）与 `app.css` 中仅供旧导航使用的样式。
5. ✅ 双账号「锁提示 / 冲突对照 / 覆盖保存 / 锁释放」已自动化为回归项（`regress collab` + `ui_check`）。
6. 建议下一步：
   - 继续帮助文字收敛（第二批）：`templates/index.html` 的令牌/行定义说明、`migrate/index.html` 的六段技术说明、两个打印页的排版与 URL 参数提示（状态表见 03 文档）；
   - 列表页已统一到第八/九/十轮：新增列表直接照 `07-设计系统.md` 3.5 + 3.6.1；
   - 旧站下线时：删除根目录共享资产、把 `config/site.yaml.asp` 的站点名/计分上限切到 `SiteSetting`。
