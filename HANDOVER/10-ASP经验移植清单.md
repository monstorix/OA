# 10 · ASP 经验移植清单

> 目的：把 v1/*.asp 里 262 条经验注释归档，并给出 v2 的移植结论。
> **两条原则**：
>
> 1. **剔除平台特定项**：AxonASP 引擎规避、G3DB/G3Crypto、ADODB/ODBC 回退、yaml 连接
>    等妥协逻辑是**平台 workaround，不是业务经验**——随旧站消失，一律不移植；
> 2. **移植必须用 Django 方式**，而不是模拟 ASP 写法。例：ASP 因 ODBC 游标不可靠
>    而手写 COUNT+LIMIT；v2 的对应物是 `Paginator`（已用），而不是把那段 SQL 原样搬来。

**结案（2026-11-04）**：深分页 86s 已由 `defer` 长文本修复并在生产验证解决
（明细见 03 的「翻页性能与徽标一致性」与「86s 定位」两节）。

## 结论速览

| 主题 | 条数 | v2 结论 |
| --- | --- | --- |
| 性能与查询（业务经验部分） | 见下 | **「列表只取展示列」已移植**（defer，200 倍）；「COUNT+LIMIT」以 `Paginator` 方式移植 |
| 数据一致性与幂等 | 见下 | 删稿清理子表、编辑锁、迁移幂等、失败显式暴露均已移植 |
| 安全与健壮 | 见下 | 改密先验旧密、导出/预览 no-store（本轮移植）、统一 404 均已移植 |
| 交互与视觉 | 见下 | 吸底保存条（ASP 原版即吸底，本轮恢复）、URL 保持干净、局部刷新均已移植 |
| **平台 workaround（不移植）** | 见下 | 引擎规避/ADODB 回退/G3DB/DSN 等，**随 AxonASP 消失，全部剔除** |

---

## 性能与查询（14 条）

| 出处 | 内容 |
| --- | --- |
| DocEdit.asp:180 | 与元数据分次查询，避免长字段与短列混查时的游标问题。 |
| docplain.asp:402 | 运行时正则（慢但结果相同，保证功能与口径不因环境差异而变）。 |
| docplain.asp:417 | 的运行时正则（慢但结果相同）。独立于 DocPlainReady——两列补建成败互不牵连 |
| docscore.asp:44 | 列表里的标签列只是展示参考。选项在服务端一次性读入数组：rsU 游标在页面后段才开启， |
| docscore.asp:45 | 若在其后再发查询会成为嵌套游标，故这里先取完（数组供 HTML 段渲染选项） |
| docscore.asp:158 | 不再 LEFT JOIN（统计仅需稿件数，查询更轻）—— |
| gjgl.asp:80 | 列表只取展示所需列、不再 SELECT d.*——DocContent/DocPlain 均为长文本， |
| gjgl.asp:82 | 白白拖慢查询与渲染；编辑/预览均按 id 另页取数，列表侧无需正文。 |
| loginsave.asp:14 | 数据库未就绪（未安装/连接失败）时引导至安装向导，避免报错 |
| rundown_lib.asp:1366 | 合计时长：itemsArr 元素 it(7)=时长文本；返回总秒数，badCnt 出参为不可识别的非空条数 |
| search.asp:82 | 手动换库等场景缺列时自动补列，补列失败回退运行时正则（慢但正确） |
| search.asp:185 | —— 早退前必须关连接 —— |
| search.asp:424 | 列表只取展示所需列、不再 SELECT d.*——DocContent/DocPlain 均为长文本， |
| search.asp:425 | d.* 会把每行的正文双份整段传回 ASP，一页 20 行白白拖慢查询与渲染； |

## 数据一致性与幂等（34 条）

| 出处 | 内容 |
| --- | --- |
| DocEdit.asp:225 | FmtDate 产出 ISO "yyyy-mm-dd"，IsDate 对 ISO 格式恒可解析，Left(,10) 幂等 |
| admin_migrate.asp:15 | 机制（全部幂等，可随每次迁移后重复执行）： |
| admin_migrate.asp:89 | —— 五、新媒用稿标记（按【新媒用稿】标题标签回填 type，幂等） —— |
| admin_migrate.asp:92 | 单条 UPDATE 全量回填，可重复执行。注意：无标记的手工指定 type 会被覆盖为 |
| admin_migrate.asp:361 | doc 审稿/类型字段：缺失才 ALTER，补列后空值规范化（幂等：已有列不触碰） |
| admin_migrate.asp:411 | 2. 主记者绑定补全：Reporter 有效且绑定缺行 → 原子补行（NOT EXISTS 防重，幂等） |
| admin_migrate.asp:449 | 绝不触碰已有有效主记者的稿件；仅对空/0 生效，幂等可重复 |
| admin_migrate.asp:547 | 全部勾选用户（含主记者）逐个补建绑定：NOT EXISTS 防重，幂等 |
| admin_migrate.asp:604 | 幂等依据 NOT EXISTS(map)；单批上限 oldBatchCap 行，浏览器端循环调用直至完成； |
| admin_migrate.asp:642 | 台账表：old_id 主键（一行只迁一次）+ doc_id 唯一（新稿不重复挂账）+ old_reporter 留档备查 |
| admin_migrate.asp:764 | 台账记账（幂等依据；失败必须显式暴露——否则重复执行会二次迁移） |
| deldoc.asp:107 | 同步清理子表遗留（子表数据与新稿严格隔离——doc.id 删除后断层会被 |
| deldoc.asp:108 | NextFreeId 自愈复用，遗留行会被继承 ID 的新稿看到）： |
| deldoc.asp:112 | （docjl 旧文档日志表已从数据库移除，不再清理） |
| dele_user_doing.asp:7 | 注：原版本在删除前查询了不存在的“单位”列（Access 遗留 schema）且读取结果未被使用，已移除 |
| docexport.asp:11 | html 为 doc.DocContent 原文（编辑器保存的 HTML，含旧稿遗留样式块）； |
| docplain.asp:23 | 迁移历史单记者数据（NOT EXISTS 幂等，可重复执行）；迁移完成后删除 |
| docplain.asp:306 | 【CONN_MODE Stage B2】幂等 UPDATE 双路下发 |
| docplain.asp:446 | tags.kind 自适应补建：缺失才 ALTER（幂等）；**只有成功才写 Session**—— |
| doctag.asp:13 | kind=3 专栏标签 → 可多个：仅补挂未挂接的稿件（重复执行幂等）； |
| doctag.asp:15 | 绑定表主键为 (doc_id, tags_id)，两条写语句均以 NOT IN / 先清后挂保证幂等， |
| insert_user.asp:70 | ID 断层复用：显式分配最小可用ID（doc.Reporter 引用守卫防止删除用户后 |
| install.asp:283 | （install.lock 缺失时的兜底防线，防止已部署站点被任何人重装覆盖） |
| install.asp:612 | 执行单条 DDL（IF NOT EXISTS 幂等：已存在视为成功） |
| migrate_guide.asp:31 | pageTitle 由 pagehead.asp 声明（与迁移页一致）：此处只赋值、不重复 Dim |
| rundown_edit.asp:169 | 不改动既有条目（幂等，可反复点「加入」） |
| rundown_lib.asp:200 | 幂等，部分成功可补齐；2.3.24 并发 DDL 丢写为响亮报错，重试即自愈）。 |
| savedoc.asp:469 | ID 自愈防污：复用的断层 ID 若有旧稿遗留子表数据，直接清遗留 |
| search.asp:724 | 仅「确认下载」为实心主操作；避免 is-link is-light 被 Bulma 覆盖为浅蓝无阴影 %> |
| tags.asp:595 | 2. 批量挂接匹配稿件（幂等：NOT IN 排除已挂接的稿件） |
| tags.asp:604 | 【CONN_MODE Stage B1】同一字面 SQL 双路下发（幂等语句无失败面； |
| tags.asp:629 | 也避免编辑权限触碰含数据库口令的配置文件。回填口径与迁移体检板块五一致。 |
| tags.asp:639 | site_settings KV 表自适应补建（CREATE IF NOT EXISTS 幂等；失败仅降级为只读默认阈值）。 |
| tags.asp:694 | 批量回填（act=docmark&go=1；幂等，单语句全量回填） |

## 安全与健壮（10 条）

| 出处 | 内容 |
| --- | --- |
| DocEdit.asp:25 | （color 进 style 属性，必须杜绝引号/特殊字符破坏 HTML） |
| doctag.asp:43 | 本页不再定义同名过程；成败由执行前后 COUNT 差自校验（见下）—— |
| migrate_dl.asp:26 | —— 取值与校验：禁止换行/引号/尖括号/分号（防止破坏生成文件与配置语法）—— |
| myinfo.asp:11 | 2. 任何修改（含仅改用户名）都必须先验证当前登录密码，防止会话被 |
| myinfo.asp:150 | —— 密保设置：同样必须先验证当前密码（与本页安全模型一致）—— |
| rundown.asp:29 | 本块只做纯字符串处理（不触 DB），故可安全置于「结构未就绪」守卫之前 |
| rundown_edit.asp:577 | · 合计标签在标题右侧（非右上角）。措辞须点明丢失范围，避免误以为每次添加都要先保存 %> |
| savedoc.asp:13 | 产生语法错误。故改用对本驱动确定可行的拼接方案，并以两道机制杜绝转义问题： |
| savedoc.asp:34 | —— SQL 字面量安全化函数：本页所有写库值必须经此二者入参 —— |
| search.asp:33 | 转义单引号，防止用户输入破坏 SQL 结构（MySQL/SQLite 通用写法） |

## 交互与视觉（13 条）

| 出处 | 内容 |
| --- | --- |
| DocEdit.asp:137 | 记录不存在：统一跳转提示页（不再裸文本输出到空白页） |
| DocEdit.asp:235 | 故必须用嵌套 If 分层守卫（docModder 新建时为空串） |
| docform_print.asp:126 | 【视觉分层（10-12 用户反馈）】工具栏按功能分色避免连片蓝：编辑（模式开关， |
| docplain.asp:376 | 编辑软锁：提示性登记（谁正在编辑），心跳超时自动失效；无外键—— |
| docscore.asp:90 | 不再像自动布局那样把余量堆在记分区右边 |
| docscore.asp:350 | （head/nav/section/container/预览浮窗/脚本）——切换月份时不再整页重绘，减少视觉闪烁。 |
| docscore.asp:383 | + 计分表单 + 表格 + 吸底条；预览浮窗与脚本留在尾部外壳，避免重复初始化。 %> |
| edit_user.asp:129 | 记录不存在：统一跳转提示页（不再裸文本输出到空白页） |
| legacy.asp:6 | 替换为本页后，IE 用户会看到本引导页，按提示改用现代浏览器访问新系统。 |
| nav.asp:3 | 会话守卫：Cookie 过期/未登录时整页跳转登录页（框架已取消，不再存在残留导航问题） |
| newdoc_check.asp:9 | 会话已失效时返回 {"ok":false}（不重定向——XHR 侧据此停止轮询并提示） |
| rundown.asp:47 | 日期翻页/删除不再整页重载；失败一律回 {ok:false}，前端回退到原链接（即原有跳转流程） |
| search.asp:901 | 两按钮间距由 .sr-actions 的 gap 提供，故不再需要 ml-2（否则双重间距） %> |

## 其它（104 条）

| 出处 | 内容 |
| --- | --- |
| DocEdit.asp:129 | status+0 / type+0 显式转整数返回，规避驱动对原始列的布尔/位类型映射 |
| admin_migrate.asp:152 | docplain.asp 提供（本页包含 docplain——避免重定义） |
| admin_migrate.asp:1093 | 必须在选项卡渲染前算好，且**不能放进上面 If stDocOld Then 块内** |
| admin_res.asp:374 | 注意：备份结果须在调用 FileLenIgnoreErr 之前判定—— |
| admin_site.asp:10 | 本站配置不再保存 server/port/name/user/password，故本页只做「真实建连一次」的自检。 |
| deldoc.asp:110 | doc_revisions / doc_edit_locks 无外键约束，必须显式删——否则新稿会看到 |
| docexport.asp:12 | ZIP 封装与 Word 兼容文档外壳由前端 batchdl.js 完成，服务端零二进制处理。 |
| docexport.asp:55 | IsNumeric（规避 1e3 / &HFF / 1,234 等歧义），超 9 位拒绝（溢出防护）—— |
| docform_export.asp:9 | 输出：**单个 xls（Excel 兼容 HTML）**——每页两篇、A5 尺寸对切，打印设置内置： |
| docform_export.asp:80 | 逐稿取数与行块生成抽至库中（与打印视图共用，避免两处重复实现） |
| docform_export.asp:95 | xls（Excel 兼容表，备用出口） |
| docform_print.asp:10 | dl=xls→ 下载 Excel 兼容表（备用出口） |
| docform_print.asp:87 | 备用出口：Excel 兼容表（attachment 响应；调用方链接需带 download 属性） |
| docmeta_edit.asp:262 | rc 各 uid 必须存在（逐个 COUNT，合作名单通常 ≤3） |
| docmeta_edit.asp:329 | 类型标签（tt>0 必须存在且 kind=2；0=清除） |
| docplain.asp:103 | 【CONN_MODE Stage B1e/B2】docplain 自用查询助手（Dp 前缀避免与宿主页 |
| docplain.asp:403 | 命名为 ContentPlainExprOf 以避免与宿主页自身的同名包装函数冲突 |
| docplain.asp:516 | 颜色/加粗等标注不改文本）不产生 D/I，此类保存不落修改记录，避免噪音版本 |
| docscore.asp:207 | pairs：保存端所需「docId_uid」对清单（规避 Form.Key 枚举的跨平台写法）， |
| docscore.asp:351 | 【片段边界原则】凡随查询参数变化的内容都必须在片段内：月份导航链接、导出链接、统计数字、 |
| docscore.asp:380 | 凡「随查询参数变化」的内容必须在片段内，否则局部刷新后外壳仍是旧参数渲染的： |
| docscore.asp:418 | data-noload：上月/下月链接同样局部刷新，避免全局遮罩弹出后无人关闭 %> |
| docscore_report.asp:20 | 解析器获取（本页不再内联解析副本）；改版时保持此风格勿增体积。 |
| docscore_report.asp:102 | UTF-8 BOM：Excel 依据 BOM 识别编码，避免中文乱码 |
| docscore_report.asp:171 | 由 scVal <> "" 拦下（CDbl 永不接收空串）——注意本页编译形态敏感， |
| editlock.asp:15 | 在新引擎压测下未复现，占位不再需要；若旧版引擎回退需重新加回。） |
| gjgl.asp:8 | 注意：sy.asp 已声明 rssy/qx/sql/i/rs，config.asp 已声明 appPath/tmpPath/n， |
| gjgl.asp:9 | 本页（Option Explicit 生效）不得重复声明这些变量 |
| gjgl.asp:243 | 上限 200 条避免超长下拉；kind 列未就绪时全部按专栏列出。 |
| gjgl.asp:639 | 排序参数后缀（放在 ? 之后、iPageNum 之前）：默认口径不写参数，URL 保持干净 |
| idalloc.asp:8 | tags.id 被 doc_tags.tags_id 引用），跳过不复用，避免复用后新旧数据错挂；**新栈已改为纯追加（不复用任何空洞），该风险自然消失** |
| keepalive.asp:4 | 仅轻触 ASP 会话以防闲置过期（引擎会话固定 20 分钟闲置失效且 Session.Timeout |
| keepalive.asp:7 | 会话已失效时返回 ok:false（绝不重定向），由前端呈现友好引导。 |
| legacy.asp:9 | 兼容：IE8+（X-UA-Compatible edge 模式）——纯 ES5 脚本、无 flex/grid、 |
| legacy.asp:27 | 现代 Chrome/Firefox/Edge 均不含两者。非 IE 直接送往新系统，避免无谓停留 |
| loginsave.asp:54 | 哈希等值不能下推 WHERE——仅按用户名取行，PwVerify 代码内分流比对。 |
| loginsave.asp:82 | 部门/部门编号/权限/序号等历史字段已停用，不再写入会话（列后续将从数据库删除） |
| loginsave.asp:127 | 不再输出旧的"正在加载请稍后"中转页） |
| migrate_dl.asp:14 | 注意：三个 .bas 各有一个常量 CFG_INI 指向本文件（默认 <工具包目录>\migrate.config.ini）， |
| myinfo.asp:142 | 同步会话与登录 Cookie，避免显示旧名/下次登录 prefilled 旧名 |
| pagehead.asp:15 | DOMContentLoaded 监听，defer 会导致注册时 __initLucide 尚未定义而失效 %> |
| rundown.asp:11 | 与审核由线下签单承担）；rundown.status 列保留但不再读写，新建固定写入 0， |
| rundown.asp:26 | —— 播出日期筛选（rd）在**动作处理之前**解析 —— |
| rundown.asp:27 | 列表页会被「写操作」的 GET/POST 再次命中（del/create…），这些请求必须带回当前查看 |
| rundown.asp:34 | —— 排序 / 局部刷新 / 就地删除的请求级开关（同为纯字符串判断，可置于守卫之前）—— |
| rundown.asp:109 | rd 必须带上——否则点排序会跳到今天；调用点在渲染期（rdShow 已赋值） |
| rundown.asp:210 | 显式分配最小可用 ID（AUTO_INCREMENT 表接受显式主键；避免插入后 |
| rundown.asp:343 | 当日（或筛选日）串联单列表（条目数子查询，单行聚合避免 N+1） |
| rundown.asp:566 | 用内联 display:none 而非 hidden 属性：Bulma 1 的层叠可能让 UA 的 [hidden] 失效 %> |
| rundown_edit.asp:11 | RnWrite）；排序交换走 (sortno,id) 双键邻位比较，规避同 sortno 死锁歧义。 |
| rundown_edit.asp:143 | 主记者为空（历史数据/未指派）时把绑定记者全部带入，避免记者列留空 |
| rundown_edit.asp:167 | 【去重】同稿已在单中则不插入——重复加入会各带一份前缀形成重复条目。 |
| rundown_edit.asp:698 | 避免笔记本屏幕上顶栏/底栏占位过多显得挤压 %> |
| rundown_export.asp:10 | 返回：JSON {"ok":true,"docs":[{"id":N,"name":"日期_标题","html":"<Word兼容doc全文档>"}]} |
| rundown_export.asp:11 | html 为完整 Word 兼容文档（横向 A4 表格），ZIP 封装由前端 ziputil.js 完成。 |
| rundown_lib.asp:15 | —— 通用助手（Rn 前缀避免与宿主页/其他 include 重名）—— |
| rundown_lib.asp:102 | —— 列保障（探针/补建合并为单函数，规避同族双函数并存触发合并单元编译缺陷）—— |
| rundown_lib.asp:753 | 避免批量导出/打印时逐稿重复查询（N+1） |
| rundown_lib.asp:762 | 正文仅在模板确实引用 content 时读取（避免无谓搬大字段） |
| rundown_lib.asp:861 | （{sitename}/{date}/{title}），不再附带记录号——单据标识由标题/日期承担 |
| rundown_lib.asp:886 | 宽度按纸面百分比（说明列 18%，内容列均分剩余）自适应页面，避免固定像素导致的 |
| rundown_lib.asp:923 | 作单据标题——加高加粗居中（不再带记录号） |
| rundown_lib.asp:947 | 行高需求按取值键语义给定（多键行取最大，避免后写的短键压低） |
| rundown_lib.asp:1017 | 会输出 height:px 的幽灵行并吞掉撑满余量——必须裁到实际行数） |
| rundown_lib.asp:1025 | · 供「打印 / 另存为 PDF」与「下载 HTML」两条出口共用；Word/WPS 不再参与排版 |
| rundown_lib.asp:1027 | SetFont 传 TTF/TTC 路径报 "undefined font"；兼容层 Fonts(name) 恒解析 Helvetica）， |
| rundown_lib.asp:1124 | 组装审播单 xls 工作表（Excel 兼容 HTML）： |
| rundown_lib.asp:1238 | 相关 pd 函数与样式一并移除，避免库内死代码抬高各宿主页合并单元体积。 |
| rundown_lib.asp:1248 | —— Word 兼容 .doc 文档外壳（导出端点用；BOM 由前端下载时前置）—— |
| rundown_pick.asp:40 | 已加入标记：rd=串联单 id 时预取本单已含稿件 id 一次（避免逐行 EXISTS）， |
| rundown_pick.asp:41 | 供编排页把「已在单中」的稿件标记出来并禁用加入——从源头防重复 |
| rundown_print.asp:100 | RnRenderTable/RnDurSum/RnTextExport 均不消费该位，兼容既有口径） |
| rundown_print.asp:213 | 无需也不能包在 @media print 里——包起来后 Chrome 打印预览不采纳 size， |
| savedoc.asp:10 | 【SQL 转义避免机制（v2）】 |
| savedoc.asp:22 | 也避免过期提交把主记者落成 0；长稿撰写场景由 DocEdit 保活机制预防 |
| savedoc.asp:165 | 文号（DocID）与栏目（lanmu）为其他部门用例，已停用，不再写入 |
| savedoc.asp:169 | 直接回编辑页。放在所有写路径之前 |
| savedoc.asp:200 | 主记者（上稿记者）= 提交人本人，服务端权威赋值：表单不再携带 Reporter， |
| savedoc.asp:201 | 规避篡改与缺字段提交把主记者清零（曾引发保存后列表显示「未知记者」） |
| savedoc.asp:397 | 才落记录——纯样式调整不创建修改记录，避免噪音版本 |
| savedocscore.asp:12 | 规避 Form.Key 枚举）；s_<docId>_<userId> = 该记者分配得分。 |
| savedocscore.asp:91 | （2026-09-24 探针实证），必须显式进回退，否则预取直接 crash |
| search.asp:9 | 说明：原页面依赖 SelectDate.asp 的 IE 日历控件，现改用 HTML5 原生 <input type="date">； |
| search.asp:54 | （Invalid class string 0x800401E3，引擎级；见项目记忆 09-20 条，当时修法即「重试 + 避免频繁创建」）。 |
| search.asp:147 | 构建查询条件（**条件一律来自 URL，不再寄存 Session**）： |
| search.asp:150 | 刷新/收藏/把结果链接发给同事也全部失效（实测确认的缺陷）。 |
| search.asp:152 | 浏览器后退回到上一次结果；服务端每次请求按 URL 重建 WHERE/ORDER（无状态、可重复）。 |
| search.asp:154 | 兼容：历史书签里的翻页串 sffy=shi 同样视为已提交，不至于变成空结果。 |
| search.asp:283 | 两端颠倒时自动对调。旧链接里的 docdata 参数保留兼容：按「单日」并入区间 |
| search.asp:311 | URL 往返，故 AJAX 只是换一种取数方式，服务端不必有第二套查询逻辑（避免双份实现漂移）。 |
| search.asp:357 | 显式选了其他键（sortKey 非空）则按该键排，相关度不再参与（避免两套顺序叠加）。 |
| search.asp:738 | 注意 GET 表单会丢弃 action 上的查询串，故「已提交」标记与页码必须做成隐藏域： |
| search.asp:785 | 关键字范围已移回关键字右侧（同一维度的两半不再分处两地）。 |
| search.asp:822 | 选项文字改用实际平台名（管理端改名后筛选与列表同步） %> |
| search.asp:900 | 不再像原先那样单独一行、只靠 12px 上边距（长标注换行时显得「贴住」上面）； |
| search.asp:980 | 内存即可——不再逐行发查询（原实现一页 20 行即 20 次数据库往返） |
| search.asp:1013 | data-live-del：脚本可用时就地删除（不再离开结果页）；back 是无脚本/失败时的回退目标 %> |
| search.asp:1138 | 翻页结果因此自足——不再依赖 Session，多标签页/刷新/分享都拿到同一套条件 |
| siteinfo.asp:45 | 并双检，避免共享 map 的无锁写竞态（生产 concurrent map fatal 整改） |
| sy.asp:3 | 注意：本文件被 gjgl.asp 包含，页面已启用 Option Explicit， |
| sy.asp:4 | 声明的变量 rssy/qx/sql/i/rs 供整页使用，宿主页不得重复声明 |
| tags.asp:158 | （稿件库/搜索/本页共用一个口径，避免列表端再硬编码 标准/新媒 与固定配色） |
| tags.asp:850 | 维护动作与分类筛选同处一行，列表本身不再被配置区块挤在中间 —— %> |
| tags.asp:1117 | 超阈值提醒也归入本块，不再悬在列表上方 —— %> |

## 平台 workaround（不移植，59 条）

AxonASP 引擎规避、G3DB/G3Crypto、ADODB/ODBC 回退、DSN/yaml 连接等——**妥协逻辑，随平台消失**。

| **平台 workaround（不移植）** | 见下 | 引擎规避/ADODB 回退/G3DB/DSN 等，**随 AxonASP 消失，全部剔除** |
| admin_res.asp:27 | 本页不触数据库（conn.asp 已建立连接）：立即释放，避免升级等长文件操作期间占用连接 |
| admin_site.asp:170 | **不再写入 database 的 server/port/name/user/password**——连接归引擎配置（见文件头与 yaml 说明） |
| conn.asp:164 | IO 慢，勿占全局锁）；仅写入时持 Application.Lock 并双检（他请求可能已 |
| conn.asp:248 | yaml 里已不再保存 server/user/password 等参数 → 若此处仍兜底 eager，等于让一个没有连接串的 |
| docscore_report.asp:178 | 连接释放：后续输出仅使用已取回的变量，不再触库（g3 与 conn 同一约定） |
| g3conn.asp:39 | 连接池调参（09-24 性能整定）：本对象为每请求一个实例，早退路径 |
| tags.asp:229 | （快），缺列回退运行时正则（慢但正确）。本页未包含 docplain.asp（AxonASP |
| userlist.asp:143 | 空态判定用 COUNT 结果（G3DB 结果集为只进游标，不依赖 BOF 属性； |
| rundown_lib.asp:217 | 且 g3 不可用时兜底。CREATE IF NOT EXISTS 幂等，四句一气执行—— |
| tags.asp:56 | 写入分工：save/del/nmthresh/docmark 走 g3.Exec（无失败面或幂等）； |
| tags.asp:696 | 【G3DB 迁移】全量幂等 UPDATE（SQL 文本两路一致） |
| conn.asp:262 | g3Ready=False 的既有降级语义呈现，不再误导到安装向导） |
| doctag.asp:241 | （g3.Exec 失败静默，写后 COUNT 差是唯一可靠判据；不足即报错，避免「假成功」） |
| rundown_lib.asp:104 | 【教训】ALTER 后必须复验：g3.Exec 失败静默，不复验会把「未补建成功」误判 |
| tags.asp:641 | 补建结果以 INFORMATION_SCHEMA 回查确认——g3.Exec 失败静默，Err 判定不可靠 |
| DocEdit.asp:162 | 【引擎规避 2.3.22】块 If 内的双分支单行 If/Then/Else 会损坏编译器块栈，改块状 |
| DocEdit.asp:220 | 隐藏域），无需再截断——【引擎规避 2.3.22】不要对 "yyyy/mm/dd HH:mm" 再做 |
| DocEdit.asp:233 | 注意：VBScript 的 And 不做短路求值，两侧都会执行——若写成 |
| DocEdit.asp:339 | 【引擎规避 2.3.22】DATETIME 列经 FmtDate 系助手格式化；身份双路解析： |
| admin_migrate.asp:310 | IIf 兼容函数（VBScript 无内置 IIf；仅本页内部使用） |
| admin_migrate.asp:702 | 【引擎规避 2.3.22】DATETIME 列返回 Date 变体，&"" 字符串化 |
| admin_site.asp:120 | （ASP 定界符以拼接构造，避免源码中出现会提前闭合脚本块的字符序列） |
| conn.asp:8 | 本文件仍保留 CFG_* 与 ADODB 回退代码，但 yaml 已不再写入这些参数（见 config/site.yaml.asp 说明）， |
| conn.asp:34 | 【CONN_MODE Stage A】ADODB 惰性打开：页面在 include 本文件之前置 |
| docexport.asp:16 | 【引擎规避 2.3.22】全文不使用单行 If/Then/Else 双分支（块栈损坏编译缺陷）； |
| docform_export.asp:15 | 【引擎规避】短语句拼接；无单行双分支 If；DATETIME 走 DATE_FORMAT。 |
| docmeta_edit.asp:24 | 【引擎规避】禁单行 If/Then/Else 双分支；SQL 短语句分段；值全部白名单化 |
| docmeta_edit.asp:80 | ⚠ VBScript 提前 Exit Function 必须先给函数名赋值——曾因 g3 成功分支直接 |
| docplain.asp:70 | 【引擎规避】本函数必须保持单一形态：同族两函数（GjdataNorm+MonthNorm） |
| docpreview.asp:31 | 再 DATE_FORMAT 字符串化；g3Ready=False 时回退 ADODB 旧行为（含原规避）。 |
| docscore.asp:502 | 【引擎规避 2.3.22】循环体内单行 If/Then/Else 改块状（编译器块栈缺陷） |
| docscore_report.asp:15 | 【引擎规避 2.3.22】本页曾触发两类引擎缺陷：①块 If 内的双分支单行 |
| doctag.asp:16 | g3 判定失败回退 ADODB 重试时不会产生重复行。 |
| doctag.asp:21 | 【引擎规避 2.3.22】全文不使用单行 If/Then/Else 双分支（块栈损坏编译缺陷）； |
| editlock.asp:13 | 在个别请求下触发引擎 VM 常量池越界（index out of range），分段写规避。 |
| editlock.asp:42 | 【引擎规避 2.3.22】单行 If/Then/Else 在页面脚本级同样会损坏编译器块栈，改块状 |
| editlock.asp:65 | 回退 ADODB 拼接（原行为）。响应保持分段输出（VM 常量池规避，见头注） |
| g3conn.asp:12 | 【引擎规避 2.3.22】全文件禁用单行 If...Then...Else 双分支写法。 |
| rundown.asp:180 | 「今天」基准与全站既有口径一致（DB 侧 CURDATE，避免应用/DB 时区不一致时错位）； |
| rundown_export.asp:12 | 【引擎规避】短语句拼接；无单行双分支 If；不读原始 DATETIME（DATE_FORMAT）。 |
| rundown_item_edit.asp:17 | 【引擎规避】禁单行 If/Then/Else 双分支；SQL 短语句分段；不读 DATETIME 列。 |
| rundown_lib.asp:13 | 【引擎规避 2.3.22】全文禁用单行 If...Then...Else 双分支；SQL 短语句分段拼接。 |
| savedoc.asp:184 | 【引擎规避 2.3.22】单行 If/Then/Else 会损坏编译器块栈（页面脚本级同样触发， |
| savedoc.asp:300 | 【引擎规避 2.3.22】块内单行 If/Then/Else 改块状（编译器块栈缺陷） |
| tags.asp:524 | 【引擎规避 2.3.22】循环体内单行 If/Then/Else 改块状（编译器块栈缺陷） |
| admin_migrate.asp:805 | 分支亦统一走 Stringify；注意 Stringify 按键名排序输出（与手拼的 |
| admin_site.asp:169 | dAdodb 透传当前开关（eager\|lazy\|off），防止保存站点信息时丢失； |
| admin_site.asp:249 | 代码侧由 G3DB.OpenFromEnv 读取（见 g3conn.asp）。本站配置不再持有 server/port/name/user/password， |
| conn.asp:35 | adodbLazy = True 即 opting-in——conn 不再每请求打开，首次 conn.Execute |
| g3conn.asp:9 | DSN 注意：mysql DSN 中密码含 @ : / 等字符需转义——当前 yaml 凭据为简单 |
| g3conn.asp:10 | 字符集；若未来改用复杂口令，此处需补 DSN 转义。 |
| g3conn.asp:20 | —— 站点 yaml 里的 database.* 因此不再是唯一来源（G3DB 移植完成后本可全部移除， |
| loginsave.asp:6 | 注意：conn.asp 中已声明 Option Explicit（页面级生效），本页所有变量均须先 Dim |
| platcfg.asp:32 | Not okP 前置判定：g3.Query 失败返回 Nothing 时 IsEmpty(Nothing)=False，不能只靠 IsEmpty |
| register.asp:16 | 4. pageTitle 由 conn.asp 统一声明（Option Explicit），本页不得重复 Dim。 |
| rundown.asp:275 | OERN 包裹吸收异常，避免响亮 500（g3 可用时不会走到本支） |
| rundown_lib.asp:45 | —— 页面资源统一释放（所有出口调用：g3 关闭置位防重复，conn 经 conn.asp |
| savedoc.asp:212 | （兼容写法：不用 .Count 属性——AxonASP 对缺失字段取值后调用 .Count 会抛 |
