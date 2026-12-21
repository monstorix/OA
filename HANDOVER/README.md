# OA 迁移项目 HANDOVER

- 更新时间：2026-12-21
- 仓库：`/home/monstorix/Git/OA`
- 分支：`feature/django-v2`
- 新栈位置：**仓库根**（`manage.py` 在根目录；Django 5.2 + Python 3.14）
- 旧 ASP 站：代码已整体移入 **`v1/`**；**生产 ASP 机已于 2026-11-05 关机**，
  `v1/` 仅作代码档案，不再对外服务
- 数据库：**生产已切 PostgreSQL 18（2026-11-06）**，`oa.settings_postgres` +
  `OA_PG_CONFIG`；MariaDB 转存档。结构在 `core/migrations`（0001 冻结 DDL、0002 ICU
  collation、0003 trgm 索引、0004 删旧词元列，后续至 0038：平台单轨化、真实 PG 生成列、
  审核流程与常用意见）；旧 ASP 机已关机。

## 仓库布局（2026-11-03 起）

```text
/home/monstorix/Git/OA
├── manage.py / oa/ / core/ / templates/ / static/ / tools/   Django 新栈（即原 v2/）
├── config/            旧站点 YAML（仅供 siteconfig_import 一次性导入）
├── HANDOVER/          交接文档
└── UX复盘与重构建议.md / 前端框架迁移可行性报告.md
```

## 一句话状态

**生产已运行 Full v2（ASP 机已关机）**：旧 ASP 不再作为回滚路径，`v1/` 仅作代码档案。
**模块迁移与 Bootstrap 6 重构均已完成（2026-12-07 已升到 Alpha2）**：全部 24 个模板统一 `extends "base_bs6.html"`，新栈不再引用 Bulma / Lucide / `ui.js` / `base.html` / `pagination.html` / `app_nav.js`（后三者已删除）。稿件编辑页已迁移并完成布局收敛：右栏改用 BS6 原生响应式 drawer，自绘抽屉/遮罩/开关 JS 已删除；WangEditor、修订记录、编辑锁、冲突对照、打印下载等既有逻辑保持不变。**2026-11-03 已完成分支预清理**：旧 ASP 文件全部归入 `v1/`，新栈提到仓库根，静态资源自包含（不再通过 `STATICFILES_DIRS` 借用旧站目录）。
**2026-12-19 已发布 v2.4.0**：新增可配置多阶段审核流程（默认单审兜底、身份组限定、审核意见公开、审后改稿提醒、常用意见与容错状态更正）；标签旧「手动挂接」页及专用规则来源已退役，收敛为智能归类通用规则与关键词快捷辅助；列表与移动端响应式完成一轮密度与布局修整。
**2026-12-19 已发布 v2.4.1**：列表视图继续收敛（编号前缀、元数据固定列对齐、表头吸顶、标签响应式分档与悬停全名、可审行状态图标融合与带色审核按钮）；修复编辑页隐藏打印表单覆盖导致的顶部空白。
**2026-12-20 已发布 v2.4.2**：移动端列表与筛选面板铺开至其余列表页、提示条分层与长编号修复、桌面审稿列借宽、稿件记录独立时间线与编辑页信息统筹、复审入口去重。
**2026-12-20 已发布 v2.4.3**：账号管理批量新增/删除/归档与稿件数据概览；权限体系重构（`review.manage` 拆分、授权子集与锁定保护、Django 原生多身份组并集、零分组收口、按用户批量指派、权限页开关+下拉功能化控件）；纯只读账号编辑页只读模式并取代预览弹窗；权限口径与入口治理（只读打印、范围过滤、`landing_url` 落地页/返回、回收站导航、迁移 0033 退役兼容键）。
**2026-12-22 已发布 v2.5.0**：授权与凭据体系统一（`core/authorization.py` 单一授权目录、凭据层与 VisibilityPolicy、OAuth 2.0 设备码/授权码 + PKCE 及网页管理/CLI 对齐、个人访问令牌 PAT）；内容编发更名与浏览器扩展分发、主题管理及 Firefox 自动签名；个人页/站点设置与 API 凭据表单页统一布局；可阅读范围与稿件列表显示范围解耦（迁移 0041），筛选与排序统一收进 dialog；界面文案全面复核，清理口语化、机器腔与照抄提示词表述。
**2026-12-21 公众号排版（扩展优先，已收敛提交）**：入口更名「公众号排版」并入内容生产组；OA 收敛为内容供给、主题治理、服务端渲染 API 与扩展分发控制面，删除独立排版工作台、预览/导出/下载旧端点与对应模板/静态资源。新增 `/wechat/` 扩展安装与使用指引页（含按当前站点地址补齐 `host_permissions` 的 Firefox XPI / Chrome ZIP 下载）与极简主题管理页；新增 `GET /api/v1/wechat/themes`、`POST /api/v1/wechat/render`，API 统一 `csrf_exempt`（只认 Bearer）。内部扩展 `extensions/wechat-bridge/`（Manifest V3，Firefox `sidebar_action` / Chrome `side_panel`）在公众号编辑器侧边栏搜索稿件、套主题、插入标题/正文：`page-bridge.js` 以 `world: MAIN` 调用官方 `__MP_Editor_JSAPI__`（`get_isready` / `get_content` / `insert_html` / `set_content`），并保留粘贴/`execCommand` 降级。微信主题迁移自 `0036_wechatstyle` 起（`tokens` 全局参数）；2026-12-21 审计整改（未提交）：扩展权限与消息来源收紧、请求竞态与插入保护、服务端 Unicode 数字与索引修复、界面文案重写、主题新增标记关键词分块样式（`0037_wechatstyle_markers`，块样式输出普通 section，源引用块也改为 section）；详见 [36-公众号排版审计与整改-2026-12-21.md](./36-公众号排版审计与整改-2026-12-21.md)。
**2026-12-21 公众号样式继承与标题清理（未提交）**：主题新增 `elements` 元素级覆盖（迁移 `0038_wechatstyle_elements`）与 11 项全局 token，合并顺序为基础预设 → 全局 token 级联 → 元素覆盖 → 标记关键词；标记关键词支持主题页任意新增并使用常见段首前缀匹配，可覆盖块样式、字号与文字颜色；编辑页重构为规则卡片 + 实时预览；渲染新增重复标题块清理（保留正文内联提及）。详见 [37-公众号样式继承与标题清理-2026-12-21.md](./37-公众号样式继承与标题清理-2026-12-21.md)。
**2026-12-21 前端审计与整改（未提交）**：公众号主题页改用 BS6 范围断点与令牌化颜色、移除自绘卡片与 Bulma 风格状态类，提示条统一 `_flash.html`、表单接入 `data-bs-validate`；元素/标记继承值改由服务端下发（`element_base` / `marker_base`），预览加请求序号与 `AbortController`；扩展面板去除与 BS6 撞名的通用类、改用 `hidden` 属性、修正 aria 并显示扩展版本；全站装饰图标补 `aria-hidden`；前端门禁扩展到全部 `static/*.css` 断点、图标可访问性与扩展静态契约。
**2026-12-21 扩展操作流重构（未提交）**：扩展设置改为独立视图，面板控件对齐 OA 令牌；稿件列表与稿件库一致按记录号倒序并显示主要数据；当前稿件区固定在列表下方；正文插入增加互斥与内容变化核对，避免官方接口失败后回退造成重复；详见 [39-扩展操作流重构-2026-12-21.md](./39-扩展操作流重构-2026-12-21.md)。
**2026-12-21 公众号标题插入修复（未提交）**：改用可见标题 ProseMirror 编辑器写入，避免只改隐藏 `textarea#title` 导致标题不显示；详见 [40-公众号标题插入修复-2026-12-21.md](./40-公众号标题插入修复-2026-12-21.md)。
**2026-12-20 代码审计整改（已提交 `246d206`、`23981f5`，未推送）**：修复找回密码限流绕过与密保答案弱哈希、批量账号越权、XLSX 公式注入、SVG 清洗、代理头信任、权限快照跨请求过期、DEBUG 默认与密钥权限、DEBUG 媒体暴露；补齐 API 坏策略 JSON 化、软删除稿件不可保存、健康检查不泄漏库名；完成 P6–P12 性能改造（审核快照请求级复用、列表数据库侧分页与聚合、`doc.status` 索引、回收站清理命令、LibreOffice 并发限制与进程组清理、API 令牌列表数据库分页）；全部旧反向代理部署记载改为生产 Apache（详见 [29-代码审计与整改-2026-12-20.md](./29-代码审计与整改-2026-12-20.md)）。

## 四大任务

| 任务 | 目标 | 当前状态 |
| --- | --- | --- |
| 1. 模块迁移 | 对照旧 ASP 功能做规范 Python 实现，避免功能损失，同时去掉旧 ASP 维护包袱 | **完成** |
| 2. UX 复盘 | 梳理信息架构、页面骨架、按钮层级与三条核心工作流的不合理之处 | 复盘报告完成，P0/P1 结构改造大部分已实施 |
| 3. 前端重构 | 用 Bootstrap 6 标准组件替代 Bulma 与早期自定义组件 | **完成**（含编辑页；v2 侧零旧资产引用） |
| 4. 数据库架构演进 | Django 原生化（migrations + `managed=True`）→ PostgreSQL 18 | **已拍板并实施；生产已切 PostgreSQL（2026-11-06）**；PG 回归收尾（`/migrate/` 列名修复，137/137） |

详细拆解见：

- [01-任务与进度.md](./01-任务与进度.md)
- [02-架构与约定.md](./02-架构与约定.md)
- [03-验证与后续.md](./03-验证与后续.md)
- [07-设计系统.md](./07-设计系统.md)（当前与后续页面必须遵守的 Bootstrap 6 组件规范）
- [08-迭代清单.md](./08-迭代清单.md)（Full v2 运维 → 清理 → 数据库演进，含回滚手册）
- [09-Django能力盘点.md](./09-Django能力盘点.md)（框架债务评估：哪些原生能力该用、哪些坚持自研）
- [10-ASP经验移植清单.md](./10-ASP经验移植清单.md)（v1 的 262 条经验注释归档与移植结论）
- [11-存储架构研判.md](./11-存储架构研判.md)（稿件分流/回收站/分区表研判：20 万行 POC 数据支撑）
- [12-审计报告.md](./12-审计报告.md)（2026-11-04 新功能审计：P0 XSS/500 修复 + BS6 幽灵类清理）
- [13-数据库引擎研判.md](./13-数据库引擎研判.md)（数据库去向：Django 原生 + PostgreSQL 方案对比、2 万行无损迁移演练与基准）
- [14-对外API契约.md](./14-对外API契约.md)（**v1 只读已实现**：鉴权/分页/增量/段落与同期声/删除同步）
- [15-稿件二次清洗方案.md](./15-稿件二次清洗方案.md)（**C1 已实现 / C2 生产已执行**：A/B/C 分级、0006 台账、apply/rollback）
- [16-站点设置存储研判.md](./16-站点设置存储研判.md)（**已实施**：站点设置迁入 `SiteSetting`，不再读写 YAML）
- [17-外部模板填充研判.md](./17-外部模板填充研判.md)（**F1–F4、G1–G6 均已实施**：外部模板 + A5 一页多篇 + 内联 PDF + 多模板/默认模板 + 模板体检与统一识别）
- [18-打印与模板架构解耦研判.md](./18-打印与模板架构解耦研判.md)（**P0/P1/P2/P3 + 动态表单类型 + 列表化工作台均已实施**：公共输出模块 `core/output/`、预留行 `keep/trim`、DOCX 多行列表续行、稿件集合与串联单输出解耦、稿件 `kind="doc"` 模板与 `{body}` 块级插入、`FormType` 类型注册表与按数据源汇总模板、模板列表/详情子页、全局静态令牌 `StaticToken`、跨数据源自动装配；P4 计划）
- [19-模板工作台重构研判.md](./19-模板工作台重构研判.md)（**两份阶段研判合并归档**：动态表单类型、按数据源解析模板、列表/详情/令牌分层、`StaticToken` 校验规则、跨数据源令牌装配表；文末标注旧自制表拆除、ODF 支持等落地后修订）
- [20-对外接口范围与命名研判.md](./20-对外接口范围与命名研判.md)（**已实施**：API 更名为「融媒体稿件系统 · 开放 API / OA Open API」，字幕降为场景；v1.4 已加串联单列表、栏目字典、标签字典）
- [21-WangEditor-Next更新机制研判.md](./21-WangEditor-Next更新机制研判.md)（**已实施**：vendor 从 6.4.1 升到 6.7.1；新增 `tools/vendor_wangeditor.py` 与版本清单，编辑页样式表改纯本地）
- [22-Bootstrap6-Alpha2升级.md](./22-Bootstrap6-Alpha2升级.md)（**已实施**：Bootstrap 6 Alpha1 → Alpha2；vendor 指纹/缓存版本、原生 `font-tabular-nums`、移除 Alpha1 dialog/drawer 补丁）
- [23-稿件修改记录显示研判.md](./23-稿件修改记录显示研判.md)（**Backlog · 暂不实施**：只读审阅视图 + 结构化 diff + 可选 Word 红线导出；未经人工明确指示，不要自动建议实施）
- [24-稿件列表视图布局研判.md](./24-稿件列表视图布局研判.md)（**已实施 · 方案 A + P2**：桌面单行主从行、操作列按内容收缩、表头吸顶、编号前缀与元数据固定列对齐、标签分档显隐与悬停全名）
- [25-用户管理与权限架构研判.md](./25-用户管理与权限架构研判.md)（**用户管理批量、权限第一轮调整、多身份组并集、零分组收口、按用户批量指派、纯只读编辑页与权限页混合控件及竖排导航重构均已实施**：批量新增/删除/按账号归档还原、权限目录 30 项盘点、授权子集校验与锁定保护、`review.manage` 拆分迁移、稿件记录可见即可看、多组权限并集与多选界面、迁移 0032/`usergroup_audit`、开关+下拉功能行、区块竖排导航与只读页徽章精简）
- [26-只读查看入口与列表动作过渡研判.md](./26-只读查看入口与列表动作过渡研判.md)（**已实施**：列表/检索预览入口改为只读编辑页、旧预览接口与设施立即移除、列表动作按编辑权自适应、统一 `can_read` 口径、`next` 返回上下文与记录页回跳）
- [27-权限入口与口径一致性复盘.md](./27-权限入口与口径一致性复盘.md)（**已实施**：只读打印修复、批量归类/串联单/审播单/计分/删除范围过滤、`landing_url` 落地页与返回入口治理、回收站作为稿件库附属入口与概览卡片、`docform.meta`/`tags.attach` 直接迁移退役与 `rundown.edit→use` 依赖）
- [28-系统操作日志与管理页信息架构研判.md](./28-系统操作日志与管理页信息架构研判.md)（**已实施**：新增 `SystemLog` 与 `/logs/` 系统操作日志页并回填存储池/API 令牌台账；存储池操作记录改为页头「操作记录」对话框 + 复用条件，查询开关移至页头；管理概览移除重复导航卡改为「系统动态」；写操作按站点/账号权限/审核流程/内容资源/存储池/API 令牌/回收站落摘要）
- [29-代码审计与整改-2026-12-20.md](./29-代码审计与整改-2026-12-20.md)（**代码审计整改记录**：S1–S8 安全、P1–P5 性能、R1–R5 健壮性、待确认项与上线现场核对；部署文档已全部转为 Apache）
- [30-写作与创作类功能研判-2026-12-21.md](./30-写作与创作类功能研判-2026-12-21.md)（**研判 · 已收到反馈**：离线前提下先做公众号排版套用与规则校对；本地模型润色/摘要列为后续可选评估，不接外部 API）
- [31-写作与创作功能实践规划-2026-12-21.md](./31-写作与创作功能实践规划-2026-12-21.md)（**实践规划 · 历史记录**：早期独立工作台/WangEditor 自输入/32 槽位版式为演进中间态，已被 34/35 收敛取代）
- [32-公众号排版样式定制机制研判-2026-12-21.md](./32-公众号排版样式定制机制研判-2026-12-21.md)（**研判 · 历史记录**：段落语义/稿件标签/HTML 结构三层标记与槽位化方案，最终收敛为 3 套内置 + 6 项参数）
- [33-公众号样式编辑器UX重构方案-2026-12-21.md](./33-公众号样式编辑器UX重构方案-2026-12-21.md)（**历史记录**：样式编辑器 UX 迭代方案；最终形态见 34/35）
- [34-微信排版工作台重构研判-2026-12-21.md](./34-微信排版工作台重构研判-2026-12-21.md)（**已拍板并实施**：工作台彻底只读并最终收敛为「主题管理 + 扩展指引」；审播单/串联单只服务签发编排；主题 3 套内置 + 6 项参数）
- [35-扩展优先微信排版架构研判-2026-12-21.md](./35-扩展优先微信排版架构研判-2026-12-21.md)（**已实施**：OA 作为内容/主题/过滤/渲染控制面，扩展侧边栏作为交互面；兼容 Firefox `sidebar_action` 与 Chrome `side_panel`；调用官方 `__MP_Editor_JSAPI__` 并保留粘贴兜底）
- [36-公众号排版审计与整改-2026-12-21.md](./36-公众号排版审计与整改-2026-12-21.md)（**审计与整改**：扩展/服务端安全与竞态修复、界面文案重写、按标记关键词分块样式与普通 section 背景块，附未验证边界）
- [37-公众号样式继承与标题清理-2026-12-21.md](./37-公众号样式继承与标题清理-2026-12-21.md)（**样式继承与标题清理**：11 项全局 token、元素级覆盖、任意标记关键词与可视化编辑页；重复标题块清理；附验证与未验收边界）
- [39-扩展操作流重构-2026-12-21.md](./39-扩展操作流重构-2026-12-21.md)（**扩展操作流重构**：独立设置视图、OA 风格控件、稿件倒序与主要数据、底部当前稿件区、插入去重；附验证与未验收边界）
- [40-公众号标题插入修复-2026-12-21.md](./40-公众号标题插入修复-2026-12-21.md)（**标题插入修复**：定位可见 ProseMirror 标题编辑器，使用 `execCommand('insertText')` 写入并回读校验；附验证与未验收边界）
- [41-开放接入与扩展分发研判-2026-12-21.md](./41-开放接入与扩展分发研判-2026-12-21.md)（**研判 + 落地**：PAT 自助签发已实现；去微信化已按推荐名称落地；OAuth 与签名分发待后续）
- [42-内容编发更名与适配器拆分-2026-12-21.md](./42-内容编发更名与适配器拆分-2026-12-21.md)（**内容编发更名**：导航/URL `/publish/` 与 `/wechat/` 重定向、API `/api/v1/themes|render` + 旧别名弃用、扩展改名 OA 编发助手并拆 `adapters/wechat/`）
- [43-OAuth设备码与授权架构-2026-12-21.md](./43-OAuth设备码与授权架构-2026-12-21.md)（**OAuth 2.0 已实现**：设备码供扩展免粘贴登录、授权码+PKCE 供 Web/桌面、刷新轮换与复用吊销、已授权应用撤销、CLI `oauthclient` 登记客户端）
- [44-授权体系一致性研判-2026-12-21.md](./44-授权体系一致性研判-2026-12-21.md)（**已拍板并实施**：站点权限/服务 token/PAT/OAuth 四类授权盘点；单一授权目录 SSOT + 统一 Credential/VisibilityPolicy + OAuth 应用网页管理页，全部按推荐落地）
- [45-个人页与站点设置布局重构-2026-12-22.md](./45-个人页与站点设置布局重构-2026-12-22.md)（**布局重构**：我的资料与站点设置统一为「身份摘要/分类导航 + 单面板」设置壳层；个人页拆分账号/登录与安全/界面外观/开放接入，站点设置拆分基础信息/配色/Logo/登录页背景，并保持提交后当前分类）
- [46-扩展自动签名流程-2026-12-22.md](./46-扩展自动签名流程-2026-12-22.md)（**Firefox 自动签名**：下载时调用本机 `web-ext sign`（AMO unlisted）并缓存；每实例本机 0600/env 凭据、不落库/不入仓/不入命令行，拒绝权限过宽配置，多实例可独立 `gecko_id`；失败降级页与未签名兜底、站点设置「扩展签名」状态面板）
- [47-个人阅读范围与稿件列表筛选-2026-12-22.md](./47-个人阅读范围与稿件列表筛选-2026-12-22.md)（**权限与筛选设计**：可阅读范围与列表默认范围解耦；内置记者组默认获可阅读他稿范围（迁移 0041），稿件列表默认只看本人并用 `?scope=` 范围筛选切换；统一筛选/排序对话框并新增记者/存储池控件、修复筛选摘要）
- [48-API凭据表单页布局整理-2026-12-22.md](./48-API凭据表单页布局整理-2026-12-22.md)（**API 表单页统一布局**：静态令牌签发/编辑与 OAuth 应用登记/编辑统一为「页头 + API 管理分区 + 主表单分节 + 右侧摘要/维护操作/说明」；共享 scope/表单 partial，移除嵌套卡片，补 OAuth 帮助入口）
- [49-编发主题排版预置与编辑布局整改-2026-12-22.md](./49-编发主题排版预置与编辑布局整改-2026-12-22.md)（**排版预置与编辑整改**：三套内置预置依据 GB/T 9704—2012 与 W3C《中文排版需求》重建（保留 slug）；新增首行缩进、加粗字重、四级标题/加粗/强调元素覆盖与分区恢复；编辑页补顶部保存、吸底保存条、覆盖计数与基于预置新建入口）
- [50-扩展签名web-ext指令核查-2026-12-22.md](./50-扩展签名web-ext指令核查-2026-12-22.md)（**签名指令核查**：确认 web-ext 10.10.0 参数/env 合法，`--channel unlisted` 仍会向 AMO 提交未公开版本；修正子进程超时覆盖验证与审批两阶段，补充重试/版本号与 AMO 提交运维说明）
- [51-扩展签名缓存失败与重复版本恢复-2026-12-22.md](./51-扩展签名缓存失败与重复版本恢复-2026-12-22.md)（**缓存失败与重复版本恢复**：提交前缓存目录可写预检；待签名标记 + 按扩展 ID/版本号从 AMO 回取已签名 XPI（JWT、内容一致性校验、pending 等待/禁用报错）；兼容升级前无标记的版本重复错误；缓存写入失败容错）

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
python3 -m pytest -m unit tests/test_static_refs.py   # 模板引用的静态文件是否都存在

# 启动开发服务
python3 manage.py runserver 127.0.0.1:8802
```

数据库连接优先读 `OA_PG_*` 环境变量；也可用 `OA_PG_CONFIG` 指向本项目自己的 TOML（`[postgres]` 段）。旧 MariaDB（`MYSQL_*` / `OA_DB_CONFIG`）只给冷归档审计用，需显式 `--settings=oa.settings`。**不再读 axonasp 的配置**（旧站下线时它会一起卸载）。仓库不保存数据库口令。

## 当前进度与下一步（2026-12-22 更新）

- **已完成**：Django 全量迁移、BS6 重构、PG 18 生产切换（0001–0006 已就绪）、
  对外只读 API v1（`20c5bd6`）、`manage.py` 环境判定修复（`8a4413b`）、
  只读清洗扫描 `docclean scan`（`32cbe94`）、**稿件二次清洗 C1**
  （`docclean apply/rollback` + `doc_clean_log`，2026-11-07）、
  **C2 生产清洗执行**（2026-11-07 完成，自动处理为主）、
  **站点设置入 DB**、**API 管理页**（`/api-tokens/`，CLI `apitoken` 的 GUI 薄包装，
  权限 `api.manage`）；**Django 原生化收尾（2026-12-18）**：平台单轨化与
  `Doc.platform` 非空外键、Doc 展示字段收敛、`DocPlain`/`DocTitlePlain` 真实 PG
  生成列（0026–0029）、Django cache、平台读取外键预取、Forms 批次 1–3、
  `schema_audit` 生成列校验、`regress`/`ui_check --target` 与 `dbport` 输出清理；
  **v2.4.0（2026-12-19）**：可配置多阶段审核流程与常用意见（迁移 0030）、
  审核意见公开与状态更正、审后改稿提醒；标签挂接收敛回通用 `TagRule`
  （旧 `/tags/attach/` 退役，0033/0034 临时迁移清理）；列表/移动端响应式与文案收敛。
  **v2.4.1（2026-12-19）**：列表单行主从行与元数据固定列对齐、表头吸顶、标签分档显隐与
  悬停全名、可审行状态图标融合与带色按钮、未审行密度收敛；修复隐藏打印表单覆盖空白。
  **v2.4.2（2026-12-20）**：其余列表页移动筛选 dialog 与紧凑卡片、提示条分层（紧凑入口/弹窗）
  与长编号省略、桌面审稿列按内容借宽、稿件记录独立时间线/紧凑差异与标题行信息统筹、
  审后改稿提示条复审入口去重。
  **v2.4.3（2026-12-20）**：账号管理批量功能（批量新增账号、批量归档/还原主记稿件、
  批量删除账号与逐账号守卫、稿件数据概览）；权限管理架构第一轮调整：新增 `review.manage`
  并迁移 0031 从 `roles.manage` 拆分审核流程、账号/权限授权子集校验与锁定保护、稿件记录页
  「可见即可看」、权限页受限授权与按用户指派搜索/分页、管理概览卡片与编辑页导出按钮按权限显示；
  Django 原生多身份组并集：权限并按所属全部身份组取并集、账号页多组多选与多徽标、
  权限设置按用户 dialog 多选、同组可见按共享任一身份组判定、审核阶段任一组命中；
  取消零分组隐式回退（迁移 0032 + `manage.py usergroup_audit` 审计/回填）、
  权限按用户批量指派（勾选 + `.app-save-bar` + 原生 dialog）、纯只读账号编辑页只读模式、
  权限页改为 5 个功能区块并混合 BS6 开关与分级下拉（迁移 0033 退役兼容键后有效 28 项 = 18 开关 + 5 下拉）；
  稿件库/检索的预览弹窗改为只读编辑页，旧 `/preview/` 接口与设施立即移除，列表动作按 `can_edit`
  自适应并支持 `next` 返回；修复只读打印 403，批量归类/串联单/审播单/计分/删除统一按可见范围与
  未删除过滤，新增 `landing_url` 落地页与返回入口治理、回收站入口按权限适配、迁移 0033 退役
  `docform.meta`/`tags.attach` 并保证 `rundown.edit → rundown.use`。
  **2026-12-20 后续 UI 调整**：只读编辑页移除与状态条重复的页头「只读」徽章；
  权限设置页 5 个权限区块改为 BS6 竖排胶囊导航（图标 + 本组权限计数）+ 标签面板，
  移动端横向换行胶囊，控件与提交字段不变；回收站归回稿件库附属入口（移除独立子导航，
  路由归入稿件库 matches，入口保留在稿件库页头）；界面文案复盘，清理权限 hint、说明与
  旧称谓中的内部表述/照抄提示词措辞（如「附属设施」「权限位」与已退役旧称）。
  **v2.5.0（2026-12-22）**：授权体系统一（授权目录 SSOT、凭据层与 VisibilityPolicy、OAuth 2.0 网页管理与 CLI/审计、个人访问令牌 PAT）；内容编发更名与浏览器扩展分发、主题管理、Firefox 自动签名；个人页/站点设置与 API 凭据页布局统一；可阅读范围与稿件列表范围解耦（迁移 0041），筛选排序统一收进 dialog；界面文案复核，清理口语化、机器腔与照抄提示词表述。
- **已知残留**：旧 Word 格式遗留的 **GB2312 字体信息乱码**暂不自动清洗；不影响稿件渲染
  （WangEditor 已有隔离），出现可见异常时再按单稿人工处理。
- **测试基线**：默认 `278 passed / 1 skipped`；`-m integration` `255 passed`（含账号批量、权限治理、多组并集、批量指派、只读编辑页/入口、公众号样式继承与标题清理用例）；
  `-m realdata --ds=oa.settings_postgres` 沿用上一轮 `104 passed`（本轮未重跑）；
  `manage.py check`、`schema_audit` 与 `makemigrations core --check --dry-run` 无问题。
- **生产跑测试**：生产运行时只装 `requirements.txt`，**不含 pytest-django**。
  必须在独立测试虚拟环境执行，否则会在收集阶段报 `ImproperlyConfigured`：
  ```bash
  python3 -m venv .venv-test
  .venv-test/bin/pip install -r requirements.txt -r requirements-dev.txt
  .venv-test/bin/python -m pytest
  ```
  不要用其他解释器的裸 `pytest`，也不要在生产运行时环境安装测试依赖。
- **阶段 C 已拍板**（写入 15 号文档第 9 节）：B 级启用（显式 `--mode repair`，默认 safe）、
  纯文本变化涨 `ver` 并写修订、按 `--ids` 逐批人工确认、回收站不纳入、冷库纳入。
- **内容资源阶段 F/G**：F1–F4 已实施（Word 模板内联 PDF 预览/打印、多套文件模板、
  默认模板、审播单与串联单按批次选模板）；G1–G6 已收尾（模板资源化、打印主入口、
  缺失回退提示、工作台入口降级、模板体检、DOCX/XLSX 统一列表式识别）。
  **下一阶段改为按 18 号研判推进**：打印抽成公共输出模块，质量保证只守“模板意图不变量”
  （非令牌内容不被改写、结构只按声明变化、条目/槽位守恒、样式随行复制、无令牌残留），
  **不再以收集新版式/统计回退率作为验收依据**；预留行是否删行由模板声明 `keep/trim`。
  模板与栏目仍属「模板与栏目」内容资源，**不迁入系统管理界面**。
- **仍需现场确认**：08 的 A 系列（备份恢复演练、`.env` 权限、Apache 静态/媒体别名、系统包、
  `X-Forwarded-Proto`）；`v1/` 已删除（tag `v1.0-final`），Apache 只承载 v2。
- **常用命令**：
  ```bash
  python3 -m pytest -q
  python3 -m pytest -q -m integration
  python3 -m pytest -q -m realdata --ds=oa.settings_postgres
  python3 manage.py docclean scan --limit 300 --json
  python3 manage.py docclean apply --ids 12,34            # 预览
  python3 manage.py docclean apply --ids 12,34 --commit   # 逐批写入
  python3 manage.py docclean rollback --log 17 --commit   # 回滚
  python3 manage.py install --check          # 确认 PG 目标
  python3 tools/regress.py --target local    # 回归（local/test/prod）
  python3 tools/ui_check.py --target local   # 浏览器行为
  ```

## 本轮（2026-11-06）要点 — manage.py 环境判定修复

- **默认 settings 改 `oa.settings_postgres`**：生产 `.env` 残留的 MariaDB 配置不再把
  `manage.py` 带向旧库；MariaDB 冷归档需显式 `--settings=oa.settings`。
- **复用 gunicorn 环境**：`manage.py` 自动发现 `WorkingDirectory`/`EnvironmentFile`
  指向本项目的 systemd 单元（**不假定服务名**，生产可能叫 `oa-prod`），读取其
  `Environment=`/`EnvironmentFile=`；找不到时读同目录运行中的 gunicorn 进程环境，
  最后读项目 `.env`；shell 变量优先。多个候选时不猜，要求 `OA_SYSTEMD_UNIT`
  显式指定；`OA_SKIP_SYSTEMD_ENV=1` 可关闭。
- **防误用**：`dbport audit/fingerprint/snapshot` 在非 MariaDB 连接下直接报错并提示
  `--settings=oa.settings`；`wsgi.py` 的兜底默认也改为 PG。
- **验证**：环境发现单测见 `tests/test_manage_env.py`；现场用
  `python3 manage.py install --check` 确认「环境来源」与「数据库配置」。

## 本轮（2026-11-06）要点 — 对外只读 API v1 落地

- **契约**：[14-对外API契约.md](./14-对外API契约.md) 升为 v1；3 项口径拍板：同期声按段首
  `【同期声】` + 常见变体（返回段落 `index`）、token 按 `data_scope` 过滤（旧 token 迁移为全站未删除）、`include_deleted` 同步删除。
- **鉴权**：`api_token` 表（迁移 0005）+ `manage.py apitoken create/list/revoke`；令牌明文只显示一次，
  库里只存 SHA-256；鉴权做成端点装饰器（只作用于 `/api/`，不给网页请求加开销）。
- **端点**：`GET /api/v1/docs`（分页/排序 `sort`+`dir`/日期/状态/标签/记者/`updated_since`/`include_deleted`）、
  `/docs/{id}`（`etag`）、`/docs/{id}/content`（`html`/`plain`/`paragraphs` + `kind=sync`）、
  `/rundowns/{id}`、`/docforms/{doc_id}`（复用打印页模板取值）。
- **增量口径**：`updated_since` 用 `COALESCE(modtime, DocData)`，历史稿 `modtime` 为空也能同步；
  `updated_at` 同口径回落 `DocData`。
- **正文不读 `DocPlain`**：生成列会去掉全部空白；`plain`/`paragraphs` 在请求时按块级标签剥离，
  保留换行、词间空格与表格制表符。
- **旧浏览器门禁**：`/api/` 加入 `LegacyBrowserMiddleware` 放行前缀，机器调用不会被换成 HTML 提示页。
- **验证**：默认 `pytest -q` = 119 passed / 1 skipped；`-m integration` = 26 passed
  （API 契约 16 例 + 原有 10）；`manage.py check` 无问题。

## 本轮（2026-11-06）要点 — MariaDB 拆除：检索词元 + 旧角色列

- **`0004_drop_token_columns`**：`SeparateDatabaseAndState` 删 `DocTitleTokens` /
  `DocTokens`（PG 执行 `DROP COLUMN IF EXISTS`，MariaDB 分支 no-op，回滚补 `text NULL`）。
- **检索链路去掉 bigram 预筛**：`search_index.py` 只保留 PG 三函数；`search_views.py` /
  `docs_edit.py` 不再读写词元；`searchsync` 命令已删除，改由 `DocPlain` + `pg_trgm`。
- **旧角色列彻底解耦**：`rbac.py` 删除 `urole` 探测/写回，`permissions.py` 删除
  `DEFAULT_UROLE_MAP`，权限页去掉「旧角色映射」，`legacy` 命令与 `tools/legacy_scan.py`
  删除。PG 库本就没有 `urole`/`sflk`，生产行为不变（解析顺序只剩「用户指派 → 默认记者」）。
- **本地开发默认切 PG**：`.env` 设 `DJANGO_SETTINGS_MODULE=oa.settings_postgres`。
- **验证**：`compileall` / `manage.py check` / `makemigrations --check` / `doc_check` 通过；
  0004 正反向在临时 schema 实测（删列 → 回滚补列）。
- **测试标准化起步**：新增 `pytest.ini` + `oa/settings_test.py` + `tests/`，
  默认 44 项 unit/门禁用例全绿；5 项结构集成用例需 CREATEDB；
  72 项真实库用例（页面/写流程/检索/账号/权限/可见性/协作/串联单/regress 桥接）经 `realdata` 标记纳入；
  浏览器与部署脚本经 `e2e`/`ops` 标记纳入统一入口。
- 文档同步：08 的 D1/D3 旧命令改标为「已由 PG 切库取代」，13 的历史命令加注说明。

## 本轮（2026-11-06）要点 — 测试体系统一 + 迁移命令化

- **pytest 成为唯一入口**：`regress` 23 个组全部原生化；`check_static` / `doc_check` /
  `fe_audit` / `deploy_check` / `audit_wiring` / `django_audit` 六个脚本退役，
  断言分别落在 `tests/test_static_refs.py`、`test_handover_docs.py`、
  `test_frontend_bs6.py`、`test_deploy_probe.py`、`test_form_wiring.py`、
  `test_django_audit.py`。
- **基线**：默认 `pytest -q` = 88 passed / 1 skipped；`-m integration` = 9 passed；
  `-m realdata --ds=oa.settings_postgres` = 104 passed。
- **旧 Access 迁移命令化**：`core/legacy_migrate.py` + `manage.py migratelegacy`
  （status / convert / import / assign，写操作带 `--dry-run`，`import` 按
  `doc_old_map` 台账幂等）；`/migrate/` 页面与导航已退役，`migrate.run` 权限键保留占位。
- **doc_old 验证方式**：生产库已被 ASP 时代全量迁入，无法再用真实归档演练；
  以旧字段结构模拟 `doc_old`（含悬空记者/斜杠日期/超范围 status），
  在 integration 用例里验证迁入字段与二次重跑幂等。
- **数据质量与对外接口起步**：新增只读 `manage.py docclean scan`（乱码/控制字符
  打分，JSON/CSV 输出，不改数据）；对外 API 契约草案见
  [14-对外API契约.md](./14-对外API契约.md)（只读 v1，待拍板同期声口径/可见范围/删除同步）。
- **文档**：02/04/08/09/13 已同步到 CLI 入口；`migrate_guide` 指引改为
  `manage.py migratelegacy import`。

## 本轮（2026-11-06）要点 — 生产 PG 回归：`/migrate/` 列名修复

- **现象**：生产切 PG 后 `/migrate/` 500：`column d.reporter does not exist`。
- **原因**：PG 把未引用的 `d.Reporter` 折叠成 `d.reporter`；迁移页大量裸 SQL。
- **修复**：`migrate_views` 统一用 `connection.ops.quote_name`；`_convert_data`
  的 `UPDATE … JOIN` 改为两库通用写法 + PG `UPDATE … FROM`；`migrate_guide`/
  `searchsync` 同步兼容。**无表结构、无数据变更**。
- **验证**：`/migrate/` 200；POST fixstruct/convert/docmark 200；oldmig/assign 实测；
  **`regress` PG 137/137、MariaDB 141/141**。
- 详见 [03-验证与后续.md](./03-验证与后续.md) 顶部。

## 本轮（2026-11-05）要点 — 数据库引擎研判 + 2 万行无损迁移演练

- **状态**：**研判完成 · 决策待拍板 · 实施未启动**。结论与 6 项待拍板决策已收入
  [13-数据库引擎研判.md](./13-数据库引擎研判.md) 第 8 节；拍板前不按推荐动生产结构。
- **结论**：性能不是换库理由（2 万行两库同量级）；真正的债是「结构不由 Django 表达」。
  推荐 **Django 原生化（migrations/managed/GeneratedField/CompositePrimaryKey）→ PostgreSQL 18**，
  分三阶段，先原地原生化再灰度切库。详见 [13-数据库引擎研判.md](./13-数据库引擎研判.md)。
- **证据**：`manage.py dbport`（audit/snapshot/restore/verify）把 20,000 篇 / 100,367 行
  从 MariaDB 13 迁到 PostgreSQL 18，存储列与生成列**逐行 SHA-256 全部一致**；
  快照 2.0s、恢复 5.8s、序列与 `AUTO_INCREMENT` 对齐。
- **基准**：列表/深页/计数/聚合差异 1–3ms；PG 检索快一个数量级（pg_trgm 替代 bigram）；写入 PG 慢 2.7×
  （100 行 4ms，绝对值小）。
- **工具**：`tools/db_bench.py`（2 万行夹具 + 两库基准）、`tools/pg_native_poc.py`
  （Django 原生模型在 PG 实建验证）、`oa/settings_postgres.py`（灰度只读配置）。
- **验证**：`regress` **137/137**（新增 `dbport` 5 项纯函数/只读检查）；`manage.py check` 无问题；`doc_check` 全部一致。

## 本轮（2026-11-05）要点 — 数据库原生化（阶段 1）

- **6 项决策拍板**（全部采用建议默认值）：先 MariaDB 原生化 → PG 灰度；无时区；
  ICU level1；`pg_trgm`；只读灰度 1 周；旧库只读 2 周。
- **模型原生**：15 张表 `managed=True`；`GeneratedField` 表达 2 个生成列；
  `CompositePrimaryKey` 替换 3 张关联表的「首列当主键」；真外键、索引与
  `CheckConstraint` 进 `Meta`；新增 `NaiveDateTimeField`（PG 端 `timestamp without time zone`）。
- **初始迁移双路径**：已有库用 `SeparateDatabaseAndState` + `CREATE TABLE IF NOT EXISTS`
  冻结 DDL，实测 15 表 DDL 指纹前后一致（只写 `django_migrations`）；空库按同一份
  冻结 DDL 建全结构（生成列 / FULLTEXT / 复合主键 / 外键 / 检查约束）。
- **配套**：`install` 改调 `migrate`；`dbindex` / `searchsync` / `docstorage`
  降为体检/修复；`regress native` 4 项锁住模型与迁移状态。
- **生产流程**：`config/db.example.toml` / `config/postgres.example.toml` 作为手动建库后的
  目标填写入口（`OA_DB_CONFIG` / `OA_PG_CONFIG`）；新增 `dbport fingerprint` 做迁移前后
  结构比对；完整步骤见 13 文档 8.4 / 8.5。
- **口径修正（2026-11-05）**：生产 ASP 机已关机、现运行 Full v2；08/13 已移除
  「并行试运行 / 回切旧站 / 冻结旧站写入」步骤，D1/D3 可随时执行。
- **验证**：`regress` 141/141；`ui_check` 全绿；空库冻结 DDL 15 表临时建/删通过。

## 本轮（2026-11-04）要点 — 存储池页面收敛

- **总览与多选合并**：记者表加勾选列，直接当批量名单（搜索 + 全选 + 吸底操作条，
  实时汇总热区/冷备篇数）；删掉 `<select multiple>` 与逐行归档/还原表单。
- **两种口径单面渲染**：列表头 `btn-check` 切换（GET + `data-auto-submit`），按日期在
  同一区块内显示日期表单与命中执行条；不再靠 CSS `:has` 同时藏着两套表单。
- **纳入查询开关**移到「操作记录」标题行；空选择/非法日期回带警告提示（不再静默）。
- **验证**：`regress` 132/132；`ui_check` 全绿；`a11y_audit` 0 低对比；`check_static` 38/0。
- **提交**：`dce4adc`。

## 本轮（2026-11-03 第二十六轮）要点 — 天蓝背景修正 + 首页直达稿件库

- **天蓝登录背景改用品牌渐变**（#1a5fb4→#3584e4→#62a0ea），与导航栏一致；blue 加入深色预设（品牌区反白）。
- **首页直达稿件库**：`/` 302 到 `/docs/`，登录默认跳转同步；删除基础状态占位页（状态信息在 `/healthz` 与管理概览）。
- **验证**：`regress` 95/95（含首页重定向断言）；`ui_check` 51 项；`a11y` 18 页全绿。

## 本轮（2026-11-03 第二十五轮）要点 — 天蓝背景 / 提示条间距 / 时间列

- **登录背景加“天蓝”**（共 5 套，默认天蓝），与站点配色选项一致。
- **提示条贴边修正**：BS6 的 `.alert` 无外边距，全局补 1rem（需要紧贴的用 `mb-0`）；`ui_check` 已加断言。
- **时间列回归**：播出/提交合并为「播出 / 提交」一列两行，md+ 常驻；平台与标签合并腾宽度；
  1440px 下标题列 685px。
- **验证**：`regress` 95/95；`ui_check` 51 项。

## 本轮（2026-11-03 第二十四轮）要点 — 站点设置栅格 + SVG Logo

- **站点设置 2×2 栅格**：信息/配色/Logo/背景四卡等高同宽（1440/1280/1024 实测成对相等，900 以下单列，390 无横溢）；
  配色卡新增迷你导航预览条。
- **Logo 支持 SVG**（≤512KB）：拒收含脚本/事件/外链的 SVG；背景仍只收位图；Apache 对 `media/site/*.svg` 加 CSP（已写入 08）。
- **验证**：`regress` 94/94；`ui_check` 49 项；`a11y` 18 页 + `--themes` 均达标。

## 本轮（2026-11-03 第二十三轮）要点 — 配色主题切换

- **5 套配色**：天蓝 / 晨雾蓝 / 墨色 / 暖阳 / 新闻纸（`core/themes.py`），只覆盖 BS6 令牌
  （`--bs-primary-*` + `--app-navbar-gradient`），导航/按钮/徽标/链接同步换色。
- **两级入口**：站点设置 → 站点配色（全站默认）；我的资料 → 界面配色（个人覆盖 / 跟随站点）。
  普通账号只能选预设，背景图仍仅管理员可传。
- **验收**：`a11y_audit --themes` 逐套审计（5×3 页全部达标）；已登录可用 `?theme=ink` 预览。
- **验证**：`regress` 93/93；`ui_check` 46 项。

## 本轮（2026-11-03 第二十二轮）要点 — 上线前最终修补

- **稿件库标题列**：1440px 下 338px → **709px**（两行截断 + 固定其他列 + `.col-aux` 次要列 ≥1600px 才显示）。
- **站点品牌**：`/site/` 可上传 Logo 与登录背景（PNG/JPG/WEBP ≤2MB，落 `media/site/`），
  登录背景 4 套预设兑底；登录/注册/找回密码改为全屏 `.auth-page`（无主栏与页脚）。
- **系统管理 IA**：子栏顺序 → 管理概览 / 站点设置 / 账号管理 / 权限设置 / 迁移体检；
  概览补「权限设置」卡片、图标与子栏对齐；账号管理去掉重复跳转按钮。
- **验证**：`regress` 88/88；`ui_check` 44 项；`a11y_audit` 18 页全绿。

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
- **路径解耦**：删掉 `REPO_DIR`、`STATICFILES_DIRS` 只留 `static/`；站点配置当时改读
  `SITE_CONFIG`，2026-11-07 已整体迁入 `site_settings`。
- **ASP 残留清理**：`.asp` 兼容路由先改为环境开关，2026-11-07 已随 D3 删除；删 `rundown_print.js` 的 lucide 残留；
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
     完成后按 [08-迭代清单.md](./08-迭代清单.md) 的阶段 A 验收；
   - **数据库演进**：阶段 1（MariaDB 原地原生化）已完成主体——15 表 `managed=True`、
     `0001_initial`（冻结 DDL）、已有库 `migrate` 零结构变更；阶段 2 前先完成
     5 个 upsert / `next_doc_id` 改造，再用生产快照复跑 `dbport` 校验；
   - **上线后**：到 `/roles/` 检查「旧角色 → 组」；确认后再执行 `legacy adopt` → `backup` → `drop --yes`；
   - **部署**：仓库根即 Django 站点根（`manage.py` 在根）；`v1/` 已删除（tag `v1.0-final`
     保留历史），不再单独部署。生产设 `OA_PARALLEL=0`；站点设置存 `site_settings`，
     旧 `config/site.yaml` 用 `siteconfig_import` 导入后可删除；
   - 每轮结束跑 `check_static` + `a11y_audit` + `regress` + `ui_check`。
