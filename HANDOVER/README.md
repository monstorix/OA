# OA 迁移项目 HANDOVER

- 更新时间：2026-11-03
- 仓库：`/home/monstorix/Git/OA`
- 分支：`feature/django-v2`
- 新栈位置：**仓库根**（`manage.py` 在根目录；Django 5.2 + Python 3.14）
- 旧 ASP 站：已整体移入 **`v1/`**（部署时单独指向该目录即可）
- 数据库：与旧 ASP 站共用的 MariaDB 旧库，零建表、零迁移

## 仓库布局（2026-11-03 起）

```text
/home/monstorix/Git/OA
├── manage.py / oa/ / core/ / templates/ / static/ / tools/   Django 新栈（即原 v2/）
├── config/            站点 YAML（site.yaml.asp 为共存期文件，可换成 site.yaml）
├── v1/                旧 ASP 站（*.asp、css/、js/、vendor/、res_import/、migrate/）
├── HANDOVER/          交接文档
└── UX复盘与重构建议.md / 前端框架迁移可行性报告.md
```

## 一句话状态

**模块迁移与 Bootstrap 6 重构均已完成**：全部 24 个模板统一 `extends "base_bs6.html"`，新栈不再引用 Bulma / Lucide / `ui.js` / `base.html` / `pagination.html` / `app_nav.js`（后三者已删除）。稿件编辑页已迁移并完成布局收敛：右栏改用 BS6 原生响应式 drawer，自绘抽屉/遮罩/开关 JS 已删除；WangEditor、修订记录、编辑锁、冲突对照、打印下载等既有逻辑保持不变。**2026-11-03 已完成分支预清理**：旧 ASP 文件全部归入 `v1/`，新栈提到仓库根，静态资源自包含（不再通过 `STATICFILES_DIRS` 借用旧站目录）。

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
- [08-旧站下线清单.md](./08-旧站下线清单.md)（并行试运行 → 正式切换 → 清理，含回滚手册）

## 现有专题报告

- [UX复盘与重构建议.md](./UX复盘与重构建议.md)
  - 旧站入口盘点、信息架构问题、四种页面原型、标签/审播单/串联单工作流、优先级建议。
- [前端框架迁移可行性报告.md](./前端框架迁移可行性报告.md)
  - Foundation / Bootstrap / 保留 Bulma 的对比、迁移路径与风险。
- Bootstrap 6 官方 LLM 参考：`https://getbootstrap.com/llms-full.txt`

这两份专题报告已随 HANDOVER 归档，作为后续参考。

## 新会话快速启动

```bash
cd /home/monstorix/Git/OA

# 基础检查
python3 manage.py check
node --check static/bs_ui.js
python3 tools/check_static.py     # 模板引用的静态文件是否都存在

# 启动开发服务
python3 manage.py runserver 127.0.0.1:8802
```

数据库连接优先读 `MYSQL_*` 环境变量；否则读 `/opt/axonasp/config/axonasp.toml` 的 `[g3db]` 段。仓库不保存数据库口令。

## 本轮（2026-11-03 第二十一轮）要点 — 遗留列清理 + 权限页重构

- **`manage.py legacy`**：`check/adopt/backup/drop/heal/restore`。本机真实删过 `urole`/`sflk`
  并跑通全量回归，再用 json 备份回滚——**删列后有回滚路**。
- **模型彻底解耦**：`OAUser` 不再映射 `urole`/`sflk`；旧角色改走 `rbac.urole_of()`（列删了就没）。
  用户新建/注册/安装管理员都不再写中文角色（共存期通过 `set_legacy_urole` 双写，删列后自动跳过）。
- **权限页重构**：左侧纵排菜单 + 右侧单对象；矩阵三列，整页 900px 一屏；删掉开发者向说明。
- **菜单改名**：账号管理（原“用户与权限”）/ 权限设置（原“身份与权限”）。
- **验证**：`regress` 85/85；`ui_check` 44 项；`a11y_audit` 17 页全绿。

## 本轮（2026-11-03 第二十轮）要点 — 权限模型 + 报告归档

- **两份专题报告已归档到 `HANDOVER/`**（`UX复盘与重构建议.md`、`前端框架迁移可行性报告.md`），链接已改。
- **授权从「中文角色」改为「权限」**：新增 `core/permissions.py`（23 个权限键）+ `core/rbac.py`
  （内置 admin/editor/reporter + 自定义组、旧角色映射、用户直接指派）；配置存 `site_settings` 的 `rbac_*` 键，**零建表**。
- **新管理页 `/roles/`**：组页签 + 权限矩阵 + 旧角色→组映射 + 按用户指派；默认矩阵与迁移前行为一致。
- **代码去硬编码**：导航按权限过滤；`_admin_guard`/`migrate`/`docform`/`rundown`/`docs._own_ok` 全部改看权限；
  `is_editor` 退化为 `docs.edit.any` 的别名。
- **sflk**：代码已零引用（旧库列保留、不改结构）。
- **验证**：`regress` **82/82**（新增 `rbac` 5 项）；`ui_check` 44 项；`a11y_audit` 17 页全绿。

## 本轮（2026-11-03 第十九轮）要点 — 分支预清理（v1/ + 根目录）

- **布局变更**：旧 ASP 站（109 个文件）全部归入 `v1/`；新栈提到仓库根（`manage.py` 在根）。
- **上次“转移失败”的真相**：文件其实已复制到 `v1/`，只是没 `git add`；36 个被删跟踪文件逐个比对，**丢失 0**。
  真正障碍是环境：长链 `git mv` 触发沙箱 bwrap 失败（命令未执行）、fish 不支持 heredoc。
- **路径解耦**：删掉 `REPO_DIR`、`STATICFILES_DIRS` 只留 `static/`、配置文件改读 `SITE_CONFIG`（`OA_SITE_CONFIG` → `site.yaml` → `site.yaml.asp`）。
- **ASP 残留清理**：`.asp` 兼容路由改为 `OA_LEGACY_ASP` 开关；删 `rundown_print.js` 的 lucide 残留；
  编辑页 WangEditor 改**只用本地**（不再等 CDN）。
- **新工具** `tools/check_static.py`：模板静态引用完整性（当前 37 处引用 / 0 缺失）。
- **验证**：`regress` 77/77；`ui_check` 44 项；`a11y_audit` 全绿。

## 本轮（2026-11-03 第十八轮）要点 — 页脚与底部空间

- **找到“预留空间”的真正原因**：BS6 alpha 的 `.dialog` 未打开时仍 `display:flex`，
  一个隐藏弹窗就撑出 600px，页面底部凭空多一截。已统一 `.dialog:not([open]){display:none}`。
- **新页脚**（34px 状态条）：`© 年份 站点名 · v2.0.0 [并行试运行]` + `健康检查` + `回到顶部`；
  短页贴底、长页跟底；打印页不带；`OA_PARALLEL=1` 才显示并行徽标。
- **编辑页刚好一屏**：`.doc-edit` 限高 + 右栏自滚，不再把页脚挤到屏外。
- 坑：`{# … #}` 不能跳行（多行注释用 `{% comment %}`）。
- **验证**：`regress` 76/76；`ui_check` 44 项（页脚贴底 + 回到顶部）；`ux_probe` 逐页量页脚位置。

## 本轮（2026-11-03 第十七轮）要点 — 布局规范 + 切换器修正

- **切换器选中态修正**（真问题）：BS6 把 `:active` 与 `.btn-check:has(input:checked)` 写在同一组，
  选中态拿的是「按下」变体——底色 #004bab（非品牌蓝）、白字变灰白 #dedede。
  已在 `app.css` 覆盖回「主题原色 + 纯白」（6.56:1），编辑页平台、检索范围、模板页路径切换全部生效。
- **布局与间距规范**（07 文档 3.15）：四种页面原型、间距标尺（4/8/12/16/24/32）、
  一条左缘、字段宽度上限、响应式降级顺序 + 6 条检查清单。
- 按规范修正：迁移体检 7 个统计块 `card card-body` → `border rounded`（卡片内不套卡片）。
- **工具**：`a11y_audit` 补上 `.btn-check` 选择器、`--palette` 增加切换器两态、新增 `--dump <path>`。
- **验证**：16 页 0 低对比 / 0 无名称图标；`regress` 75/75；`ui_check` 42 项。

## 本轮（2026-11-03 第十六轮）要点 — 颜色与对比度规范

- 新增 `tools/a11y_audit.py`：逐页实测对比度（含渐变/半透明合成）、`--palette` 语义色矩阵、`--icons` 间距审计。
- **修掉 7 组不达标**：实心 success 2.82、danger 4.42；浅底上的 success/warning/info 3.1–3.7；主栏白字叠白底 3.5–3.8。
- 改为**覆盖 `--bs-success/danger/warning/info-*` token**（实心 700、浅底文字 700/800），所有组件自动一致；删掉逐个 `.btn-solid.theme-*` 局部修正。
- 品牌主色统一 `#1d5caf`（徽标与实心按钮不再一深一浅）。
- 规范写入 07 文档 **3.13 颜色与对比度**、**3.14 图标规范**（含图标语义映射表）。
- 结果：16 页 / 0 低对比 / 0 无名图标按钮 / 0 间距违规。

## 本轮（2026-11-03 第十五轮）要点 — 模板复制

- 模板行动作：编辑 · **复制（图标）** · 设为默认 · 删除；串联单/审播单两套一致。
- 复制走**预填弹层**（`?copy=<id>`）：`id` 置 0、名称加「（副本）」、其余字段全拷，改名后保存即新建（不覆盖原模板）。
- `regress` **75/75**（新增「复制模板」：弹层自动打开 + id=0 + 保存后是新增且列定义一致，自清理）。

## 本轮（2026-11-03 第十四轮）要点 — 检索结果区

- **新增命中高亮**：`_highlight()` 按检索口径（空白不敏感）把命中词包成 `<mark>`，先转义再拼，相邻区间合并；
- **密度**：检索表 `.app-table--compact`、列宽显式分配（标题列 auto + `fw-semibold`）、计数与页码合为一个徽标；
- **验证**：`regress` **74/74**（新增命中高亮 + P4 默认模板回归）；`ui_check` 全绿 42 项。
- **P4 复核**：默认模板（`tpldefault` + `_template_for` 回退链）与栏目联动（`tpl_rowdef.js`）均已落地，本轮补了默认模板的自动化回归；「模板复制」仍属未做。

## 本轮（2026-11-03 第十三轮）要点 — 打印页工具条

- 两个打印页工具条统一为一行：`[←] 标题 · 副标题（含空白行数） | [模板▾] [✎ 编辑] [⬇] [打印 / PDF]`；导出从文字菜单改图标 + `menu`，模板选择放最左，「空白补记行」进副标题。
- **两个 flex 坑**（已写入 07）：`.form-control` 的 `width:100%` 会让 flex 容器的 max-content 算成 min-content，导致最后一个按钮换行；`margin-left:auto` + `flex-wrap` 会先分外边距再压窄子项。
- 新增 `.app-page-headline`（副标题单行省略）与页头变体 `.app-page-header--split`。
- **回归**：`ui_check` 新增打印页「工具条动作单行」 2 项，共 **42 项**。

## 本轮（2026-11-03 第十二轮）要点 — 帮助文字收敛（第二批）

- **模板与栏目**：页头「?」弹层收下两条产出路径的区别、行定义写法、XLSX 令牌规则；删掉字段对照表底部的「规则」段落；去掉路径切换行重复的副标题。
- **迁移体检**：页头「?」弹层收下五步与风险（幂等 / 事务化 / 单批 200 行 / 类型覆盖）；五节卡片的 `form-text` 全部移除，缺失数改为徽标，覆盖风险写进确认弹窗；三处表格去 `table-card`，不再在卡片里套带框卡片。
- **打印页**：串联单打印页只留「空白补记行 N 行」，去掉 URL 参数提示；审播单副标题（每页两篇/对切/虚线）保留。
- **验证**：`regress` 72/72；`ui_check` 全绿（40 项，帮助弹层已覆盖 4 个页面）。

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
- 新增 **`tools/ui_check.py`**（playwright 行为级检查，14 项：平台切换、记者搜索、标签点选/移除、打印输出、docx 下载请求、修订浮层、移动端抽屉，另扫 15 个页面的 JS 异常）。
- 新增 **`tools/regress.py`**（57 项回归基线，写操作自清理）：页面 20 项、编辑页契约、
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
   - **上线前最终修补**（试用反馈 3 项：稿件库标题列宽度 / 站点 Logo 与登录背景 / 系统管理按钮与顺序），
     完成后按 [08-旧站下线清单.md](./08-旧站下线清单.md) 的阶段 A 验收；
   - **上线后**：到 `/roles/` 检查「旧角色 → 组」；确认后再执行 `legacy adopt` → `backup` → `drop --yes`；
   - **部署**：仓库根即 Django 站点根（`manage.py` 在根），`v1/` 单独部署为旧站；
     并行期设 `OA_PARALLEL=1`；旧站下线后设 `OA_LEGACY_ASP=0` 并建 `config/site.yaml`；
   - 每轮结束跑 `check_static` + `a11y_audit` + `regress` + `ui_check`。
