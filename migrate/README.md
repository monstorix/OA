# 旧系统数据迁移工具包（migrate/）

把「旧系统 Access 库 → 本系统 `doc_old` → 正式库 `doc`」这条链收拢成**一个入口、一份配置、一套报告**。

> 本工具包只负责**离线重活**（Access 取数、Word 转 HTML、写 SQL、导库）。
> 入库之后的**迁入与体检**在网页端完成：`管理中心 → 迁移数据体检`。

---

## 0. 为什么是「离线工具包」而不是网页上传

| 事实 | 结论 |
|---|---|
| 旧库 200M+，且正文是 **OLE 包装的 .doc 二进制** | 引擎上传上限 25M，且服务端没有 Access/Word |
| `.doc → HTML` 需要 **Word COM**（保留修订/批注处理），LibreOffice 只是后备通道 | 这一步只能在**装了 Word 的 Windows** 上做 |
| Access 库跨平台承载能力差 | 旧库不上服务器，只在本地 Windows 操作 |

所以流程固定为：**在旧库所在（或已复制旧库）的 Windows 机器上跑工具包 → 数据直接写入站点数据库 → 网页端体检与迁入**。

---

## 1. 前置条件（缺一不可）

| 项 | 要求 | 怎么确认 |
|---|---|---|
| 操作系统 | Windows（64 位） | — |
| PowerShell | **Windows PowerShell 5.1**（`powershell.exe`，**不是** pwsh 7） | `migrate.cmd check` 会自检 |
| Microsoft Word | 2007 及以上（用于 .doc 转换） | `migrate.cmd check` 会启动一次 Word 探测 |
| Microsoft Access | 用于运行三个 `.bas` 模块（复制旧库后在其中执行） | — |
| MySQL 客户端 | `mysql.exe` 在 PATH，或在配置里写完整路径 | `migrate.cmd check` 会自检 |
| 网络 | 能连到站点数据库（本机/内网均可） | `check` 会读一次目标表 |
| 磁盘 | 工作盘预留 ≥ 旧库正文体积的 2 倍 | `check` 会报告剩余空间 |
| 数据库口令 | 通过环境变量提供，**不写入任何文件** | 见下节 |

### 口令怎么给（不落盘）

```cmd
rem 只在当前命令行窗口有效（推荐）
set MYSQL_PWD=你的口令
migrate.cmd check
```

或写入用户环境变量（注意：本机其他程序可读）：

```cmd
setx MIGRATE_DBPASS 你的口令
```

> ⚠️ 历史脚本 `run_convert.bat` 曾把口令**明文写在文件里**，已删除。
> 如果该口令仍在使用，建议在数据库侧**改一次口令**（工作副本、备份、聊天记录里可能仍有残留）。

---

## 2. 数据流总览（5 步）

| 步 | 在哪做 | 工具 | 输入 → 输出 | 可重复执行？ |
|---|---|---|---|---|
| ① 库内过渡迁移 | Access（**旧库副本**） | `DataMigrate.bas` | `Doc` 增列 `Reporter/modder/status` 并写值、用户名→ID 匹配、状态映射；另建 `tbl_MigrationLog` | ✅ 幂等 |
| ② 导出正文 | 同上 | `ExportOLE.bas` | `Doc.DocContent`（OLE BLOB）→ `ExportedFiles\<id>.doc` | ✅ 覆盖重写 |
| ③ 导出元数据 | 同上 | `ExportDocMeta.bas` | `Doc` 元数据 → `out\import_meta.sql` + `out\meta_report.txt` | ✅ `ON DUPLICATE KEY UPDATE` |
| ④ 装载元数据 | Windows 命令行 | `migrate.cmd meta` | `import_meta.sql` → 数据库 `doc_old`（**不含正文**） | ✅ 幂等 |
| ⑤ 转换正文 | 同上 | `migrate.cmd convert` | `ExportedFiles\*.doc` → HTML 清洗 → `doc_old.DocContent`（并入） | ✅ 幂等 + 断点续跑 |
| 收尾 | **网页端** | `管理中心 → 迁移数据体检` | `doc_old` → `doc`（台账 `doc_old_map` 记录对应关系） | ✅ 幂等 |

**为什么③④要先于⑤**：正文转换用「并入模式」——**只 UPDATE 目标表里已存在的 ID，不新增行**。
所以必须先把元数据（含 `id`）装进 `doc_old`，否则整批会进「孤儿清单」而不入库。

---

## 3. 一次性准备

1. **复制旧库**（务必）：
   ```
   copy 旧系统.mdb  D:\Migrate\g3.mdb
   ```
   第 ① 步会**修改**库结构，所以只在副本上做；原始档案保持不动，作为对证。

2. **获取并放置工具包**（两种方式任选）：
   - **从站点下载（推荐）**：登录后进入 `管理中心 → 迁移数据体检 → 迁移准备`，
     那里逐文件列出了工具包（含大小与用途）并提供直链下载；
   - 或直接从发行包/仓库的 `migrate/` 目录复制。
   放到 Windows 机器上的**同一个目录**（默认 `D:\Migrate\toolkit\`，可自定；
   工具包内部用 `%~dp0` 取路径，**不写死**，放哪都行）。

3. **准备配置**：可在上述「迁移准备」面板填好路径与数据库信息，点「生成配置」后
   **下载 `migrate.config.psd1`**（含 UTF-8 BOM，直接可用；**不含口令**）；也可手工编辑。
   配置里必须与 `.bas` 同步的项：

   | 配置项 | 同时对应脚本里的常量 |
   |---|---|
   | `ExportedFiles` | `ExportOLE.bas` → `CFG_OUT_DIR` |
   | `MetaSql` / `MetaReport` | `ExportDocMeta.bas` → `CFG_OUT_SQL` / `CFG_OUT_REPORT` |
   | `TargetTable` | `ExportDocMeta.bas` → `CFG_TARGET_TABLE` |
   | `DocTable` | `ExportOLE.bas`、`ExportDocMeta.bas` 的 `CFG_TABLE*`；`DataMigrate.bas` 的 `TBL_DOC` |
   | `UserTable` | `DataMigrate.bas` → `TBL_USER` |
   | `DocIdCol` | `ExportOLE.bas` → `CFG_ID_COL`；`DataMigrate.bas` → `FLD_DOC_ID` |
   | `BlobCol` | `ExportOLE.bas` → `CFG_BLOB_COL` |
   | `UserIdCol` / `UserNameCol` | `DataMigrate.bas` → `FLD_USER_ID` / `FLD_USER_NAME` |

   **不用自己核对**：`migrate.cmd check` 会把上面 13 项逐条比对，不一致直接报错。
   （这替代了老流程里「每份旧库手工 verify per copy」的做法。）

4. **确认目标库/表就绪**：站点安装向导已建 `doc_old` 空表；`check` 会验它可读且含 `DocContent` 列。

---

## 4. 操作步骤

### 第 0 步：预检（先跑这个）

```cmd
cd /d D:\Migrate\toolkit
set MYSQL_PWD=你的口令
migrate.cmd check
```

预期：`PowerShell 5.1 / 配置 / 口令 / doc_old 可读 / mysql / Word COM / VBA 常量一致` 全部 `[OK]`。
有 `[失败]` 就先按提示处理，别往下走。

### 第 1~3 步：在 Access 副本里运行三个模块

打开 `D:\Migrate\g3.mdb`（副本）→ `Alt+F11` → 文件 → 导入文件 → 依次导入三个 `.bas` → 依次运行：

| 顺序 | 模块 | 过程名 | 产物 |
|---|---|---|---|
| ① | `DataMigrate.bas` | `Migrate_Doc_TransitionalData` | 库内 `Reporter/modder/status` + `tbl_MigrationLog` |
| ② | `ExportOLE.bas` | `ExtractOLEObjects` | `D:\Migrate\ExportedFiles\*.doc` |
| ③ | `ExportDocMeta.bas` | `ExportDocMeta` | `D:\Migrate\out\import_meta.sql` + `meta_report.txt` |

> 运行前请确认 `DataMigrate.bas` 顶部 Configuration 区的表名/列名与旧库一致
> （`check` 已按配置核对过；若你的旧库列名特殊，改 `.bas` 与配置两边）。
> 三个 `.bas` 保持**纯 ASCII**（Access 按系统 ANSI 导入，UTF-8 中文会乱码），所以模块内提示是英文。

### 第 4 步：装载元数据

```cmd
migrate.cmd meta
```

预期：`元数据导入完成` + `doc_old 行数：0 → N` + 与 `meta_report.txt` 的 `Rows` 对账一致。

### 第 5 步：转换正文（耗时最长，可中断续跑）

先小样试跑：

```cmd
migrate.cmd convert -Limit 20
```

确认这 20 篇在网页端「迁移体检」里看上去正常后，正式全量：

```cmd
migrate.cmd convert
```

- 中断了？**直接再跑一遍**：工具包会自动生成「跳过清单」（目标表里已有正文的 ID）跳过已完成的。
- 要全量重跑：`migrate.cmd convert -NoResume`。
- 想加速：`migrate.cmd convert -Partitions 4`（会同时开多个 Word 实例，按 CPU/内存调整）。

### 收尾：网页端迁入与体检

管理中心 → **迁移数据体检**，按标签页顺序：

1. **结构体检** → 执行转换（补列/补表，幂等）
2. **数据转换** → 执行转换（主记者绑定与自愈）
3. **旧库迁移** → 开始迁移（`doc_old` → `doc`，每批 200 篇，自动连续执行直到完成）
4. **无主指定** → 批量指定主记者（迁移后少量缺失可在此处理）
5. **新媒标记** → 按标题回填稿件类型

迁移完成后 `doc_old` 仍保留（只读），可随时对账；确认无误后再由运维决定是否清理。

---

## 5. 报告与对账

| 位置 | 内容 |
|---|---|
| `out\report-<时间>.txt` | 每次 `migrate.cmd` 运行的完整输出（含预检结论） |
| `out\meta_report.txt` | 第 ③ 步导出行数、空值统计、跳过的列、源库路径 |
| `out\skip_ids.txt` | 断点续跑清单（下一次 `convert` 会跳过这些 ID） |
| `doc_work\convert_p<N>.log` | 每分片的转换日志（`[完成]/[失败]/[隔离]/[并入跳过]`） |
| `out\meta_import_stderr.log` | 元数据导入失败时的 mysql 错误文本 |
| 网页端「旧库迁移」面板 | 总数 / 待迁移 / 主记者可回挂与需人工指定 的实时统计 |

**一次成功迁移的三个对账点**：

1. `meta_report.txt` 的 `Rows` ≈ `doc_old` 行数；
2. 转换日志里 `对账: 应并入=N 孤儿跳过=0`（**孤儿不为 0 说明第 ④ 步没装好**）；
3. 网页端「旧库迁移」显示 `待迁移 = 0`，且「已迁移稿件主记者缺失/悬空」清单处理完毕。

---

## 6. 常见问题

| 现象 | 原因与处理 |
|---|---|
| `找不到 mysql 客户端` | 装客户端，或把 `MysqlExe` 配成完整路径 |
| `未提供数据库口令` | 先 `set MYSQL_PWD=...`（注意 `setlocal` 只在本窗口有效） |
| 启动 Word 失败 | 确认装了 Word；若 WPS 占了 `.doc` 关联，仍应能启动 Word（脚本用 COM 明确调用 Word） |
| 转换卡住/Word 无响应 | 脚本每 `WordRestartEvery` 份会重启 Word；把该值调小（如 100）再跑，断点续跑会跳过已完成 |
| 日志里大量 `[并入跳过]`（孤儿） | `doc_old` 缺这些 ID → 回第 ④ 步（或旧库 `id` 与导出文件名不一致，检查 `DocIdCol`） |
| 日志里 `[隔离]` 的文件 | 该文档异常（受保护/损坏）；清单在 `doc_work\quarantine_p<N>.txt`，可人工另存为 .doc 后重跑 |
| 提示 `VBA 常量与配置不一致` | 按提示把 `.bas` 里的常量或配置改成一致（两者必须同值） |
| 元数据导入报 `Unknown table 'doc_old'` | 站点还没安装/未建表：先跑安装向导，或用网页端迁移体检的「结构体检」建表 |
| 中文在 Access 里乱码 | `.bas` 必须保持**纯 ASCII**（提示信息用英文）；不要把 UTF-8 中文写进 `.bas` |

---

## 7. 工具包文件清单

| 文件 | 作用 | 用户需要改吗 |
|---|---|---|
| `migrate.cmd` | **唯一入口**（拉起 PowerShell 5.1，转交参数） | 否 |
| `Migrate.ps1` | 编排器：预检 / 元数据 / 转换 / 报告 | 否 |
| `migrate.config.psd1` | **唯一配置** | ✅ 必改（路径/库/表名） |
| `Convert-DocToHtml.ps1` | 正文转换引擎（Word COM + LibreOffice 后备 → SQL） | 否（参数由编排器传） |
| `DataMigrate.bas` | 第 ① 步（Access） | 表名/列名不同才改 |
| `ExportOLE.bas` | 第 ② 步（Access） | 同上 |
| `ExportDocMeta.bas` | 第 ③ 步（Access，新增） | 同上 |
| `README.md` | 本文档 | 否 |

---

## 8. 工程约定（改工具包时请遵守）

1. **`.bas` 保持纯 ASCII**：Access 按系统 ANSI 导入，UTF-8 中文必乱码；面向用户的提示写英文。
2. **`.ps1` / `.psd1` 存为 UTF-8 **带 BOM**：Windows PowerShell 5.1 对无 BOM 文件按 ANSI 解码，中文会乱码。
3. **`.cmd` 用 UTF-8 无 BOM** + 首行 `chcp 65001`：BOM 会让 cmd 误解析第一行。
4. **口令永不落盘**：只走环境变量；日志与报告里不出现口令。
5. **工作副本原则**：第 ① 步会改库结构，只在副本上做。
6. **配置单一来源**：路径/表名只写在 `migrate.config.psd1`，靠 `check` 与 `.bas` 常量互相校验。
7. **幂等优先**：每一步都允许重复执行（`ON DUPLICATE KEY UPDATE` / 台账 / 跳过清单）。

---

## 9. 本期（一期）范围与后续

**已完成**

- 单入口 `migrate.cmd` + 单配置 `migrate.config.psd1`（取代原先散落、写死路径的 `run_convert.bat`）
- 去掉明文口令与硬编码路径；口令改走环境变量
- 新增 `ExportDocMeta.bas`：**补齐 `doc_old` 元数据装载闭环**（此前这一步在仓库里没有任何实现，正文并入必然大面积落孤儿）
- `-SkipList` 断点续跑 + 统一报告（`out\report-*.txt`）+ 13 项 VBA 常量↔配置自动核对
- 预检阶段化：PowerShell/Word/mysql/路径/磁盘/目标表/VBA 一致性

**二期（网页侧轻接线，已完成）**

- `管理中心 → 迁移数据体检 → 迁移准备`（新选项卡）：工具包逐文件直链下载（含大小/用途）、
  填表即生成并下载 `migrate.config.psd1`（不含口令）、以及「导入后校验」状态卡与结论；
  全新迁移的站点默认落在该选项卡，已导入过数据的站点仍默认落在「结构体检」。
- 安装向导完成页把「导入旧系统数据」改为指向「迁移准备」的两步引导（下载离线工具包 → 导入后回页迁入）。
- 下载端点 `migrate_dl.asp`（仅管理员，参数校验后生成配置，UTF-8 带 BOM，`Content-Disposition: attachment`）。

**后续（三期，可选）**

- 网页端「迁入前准备」面板：展示本手册要点、生成配置片段（不含口令）、提供「我已导入 `doc_old`」一键校验
- 安装向导完成页给出「全新使用 / 从旧系统迁入」两条引导（**不改动安装向导本体**）
- 若确需向导感，再单独加一个迁移引导页（分步清单 + 进度勾选）

> ⚠️ 说明：本工具包代码在开发环境（Linux）**无法实际运行验证**，因此第一次使用请务必先跑
> `migrate.cmd check`，并把输出（`out\report-*.txt`）反馈回来——预检的设计目标就是让问题在
> 「动手之前」暴露。
