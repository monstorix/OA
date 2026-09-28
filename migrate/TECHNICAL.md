# 旧系统数据迁移工具包 · 开发与维护说明

面向**维护/二次开发**本工具包的人。操作步骤请看 [`README.md`](README.md)（运维只需那一份）。

---

## 1. 为什么是「离线工具包」

| 事实 | 推论 |
|---|---|
| 旧库示例 200M+，正文是 **OLE 包装的 .doc 二进制** | 站点引擎上传上限 25M，且服务端没有 Access/Word |
| `.doc → HTML` 必须靠 **Word COM**（要处理修订/批注），LibreOffice 只能当后备通道 | 这一步只能在装了 Word 的 Windows 上做 |
| Access 库跨平台承载能力差 | 旧库不上服务器，只在本地 Windows 操作 |

因此流程固定为：**Windows 侧取数与转换 → 直接写入站点库的中间表 `doc_old` → 网页端迁入与体检**。

## 2. 数据流与幂等

```
Access Doc ─①DataMigrate─▶ Doc(+Reporter/modder/status, tbl_MigrationLog)
           ─②ExportOLE──▶ ExportedFiles\<id>.doc
           ─③ExportDocMeta─▶ out\import_meta.sql (INSERT ... ON DUPLICATE KEY UPDATE)
                                        │
                        ④migrate.cmd meta ─▶ doc_old（元数据；**不含 DocContent**）
                        ⑤migrate.cmd convert ─▶ doc_old.DocContent（并入）
                                        │
                  网页 in doc_old ▶ doc + 台账 doc_old_map(old_id PK, doc_id UNIQUE, ...)
```

- **④ 必须先于 ⑤**：正文转换用并入模式（`-MergeOnly`），只 `UPDATE` 目标表**已存在**的 ID，
  不新增行。缺 ④ 会让整批进「孤儿清单」而不入库——这是本工具包二期补上的最大缺口。
- 幂等依据：④ 靠 `ON DUPLICATE KEY UPDATE`；⑤ 靠台账/主键；网页迁入靠 `doc_old_map` 的 `NOT EXISTS`。
- 断点续跑：编排器按「目标表里已有正文的 ID」生成 `out\skip_ids.txt`，转给转换脚本的 `-SkipList`。

## 3. 文件与内部职责

| 文件 | 关键点 |
|---|---|
| `migrate.cmd` | 固定调用 `%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe`；用 `%~dp0` 定位脚本（工具包可任意放置）；无参数时 `pause`，便于双击 |
| `Migrate.ps1` | 阶段 `check / meta / convert / report / all`；`check` 做 8 类预检；`convert` 单分片时直接调用（进度实时可见），多分片用 `Start-Process` 并行并各自写 `out\convert_p{n}.out.txt` |
| `migrate.config.psd1` | 唯一配置（21 项）；**口令不存在这里**（走 `MYSQL_PWD` / `MIGRATE_DBPASS`） |
| `Convert-DocToHtml.ps1` | 正文转换引擎：Word COM 主通道 + LibreOffice 后备；自带接受修订、批注处理、受保护文档解除、分片、每 N 份重启 Word、`-MergeOnly`、`-SkipList`、`-Import`（直连 mysql）；必须 Windows PowerShell 5.1（COM 适配器，禁 pwsh） |
| `DataMigrate.bas` | Access 侧：给 `Doc` 增列 `Reporter/modder/status`、用户名→ID 匹配、状态映射、写 `tbl_MigrationLog`；另有 `Report_Schema`/`Backup_DocTable`/`Verify_Doc_Migration` |
| `ExportOLE.bas` | Access 侧：遍历 `DocContent` BLOB，定位 CFB 签名剥掉 Access OLE 包装头，导出 `<id>.doc`（非 Word 型存 `.bin`） |
| `ExportDocMeta.bas` | Access 侧：元数据 → `import_meta.sql` + `meta_report.txt`；列自适应（缺列跳过并记录）、空值→NULL、文本转义与转换脚本同口径 |

## 4. 配置项 ↔ 宏常量（`check` 会逐条核对，13 项）

| 配置项 | 对应常量 |
|---|---|
| `ExportedFiles` | `ExportOLE.bas` → `CFG_OUT_DIR` |
| `MetaSql` / `MetaReport` | `ExportDocMeta.bas` → `CFG_OUT_SQL` / `CFG_OUT_REPORT` |
| `TargetTable` | `ExportDocMeta.bas` → `CFG_TARGET_TABLE` |
| `DocTable` | `ExportOLE.bas` / `ExportDocMeta.bas` 的 `CFG_TABLE*`；`DataMigrate.bas` → `TBL_DOC` |
| `UserTable` | `DataMigrate.bas` → `TBL_USER` |
| `DocIdCol` | `ExportOLE.bas` → `CFG_ID_COL`；`DataMigrate.bas` → `FLD_DOC_ID` |
| `BlobCol` | `ExportOLE.bas` → `CFG_BLOB_COL` |
| `UserIdCol` / `UserNameCol` | `DataMigrate.bas` → `FLD_USER_ID` / `FLD_USER_NAME` |

> VBA 不能直接读 `.psd1`，所以宏里保留常量是必需的；**但不必人工对照**——`migrate.cmd check`
> 会比对并报错，这正是替代老流程「每份旧库手工 verify per copy」的做法。

## 5. 编码 / 行尾 / 口令约定（踩过坑，务必遵守）

| 类型 | 编码 | 行尾 | 原因 |
|---|---|---|---|
| `.bas` | **纯 ASCII** | CRLF | Access 按系统 ANSI 导入 .bas，UTF-8 中文必乱码 → 模块内提示一律英文 |
| `.ps1` / `.psd1` | **UTF-8 带 BOM** | LF | Windows PowerShell 5.1 对无 BOM 文件按 ANSI 解码，中文会乱码 |
| `.cmd` | UTF-8 **无 BOM** + `chcp 65001` | CRLF | BOM 会让 cmd 误解析第一行 |
| `.md` | UTF-8 | LF | — |

其它：**口令永不落盘**（只走环境变量，日志/报告里不出现）；第 ① 步会改库结构，故只在**副本**上运行。

## 6. 报告与对账口径

| 位置 | 内容 | 用途 |
|---|---|---|
| `out\report-<时间>.txt` | 每次 `migrate.cmd` 的完整输出（含预检结论） | 交差/反馈的主文件 |
| `out\meta_report.txt` | `Rows`（导出行数）、`NullCounts`、`ColumnsSkipped`、源库路径 | 与 `doc_old` 行数对账 |
| `out\skip_ids.txt` | 断点续跑跳过清单 | 下一次 `convert` 读取 |
| `doc_work\convert_p<N>.log` | 每分片转换日志，关键词 `[完成]` `[失败]` `[隔离]` `[并入跳过]` `对账:` | 判断孤儿与失败 |
| `out\meta_import_stderr.log` | mysql 原始错误 | ④ 步失败时看这里 |
| `doc_work\quarantine_p<N>.txt` | 隔离清单（含原因） | 人工补救 |

**孤儿 ≠ 0 几乎总是「④ 没跑或跑错表」**，而不是转换脚本的问题——先查这条。

## 7. 已知限制 / 未验证项

- **本工具包未在 Windows 实机执行过验收**（开发环境为 Linux）。首次使用务必先跑 `migrate.cmd check`，
  并把 `out\report-*.txt` 反馈回来。`check` 的设计目标就是让问题在动手前暴露。
- 站点引擎**按页面 mtime 缓存**编译结果：合并到生产后需**重启引擎**再验收（写页面级测试探针时，
  同一秒内重写同名文件可能取到旧内容——每个动作换文件名）。
- Word COM 为单实例串行；分片并行以「多个 Word 实例」实现，受 CPU/内存限制。
- VBA 侧无法与配置共用单一来源（见 §4 说明），后续可考虑让 `.bas` 读一个简单 INI 以消除重复。

## 8. 变更历史

| 期 | 内容 |
|---|---|
| 一期 | 单入口 `migrate.cmd` + 单配置 `migrate.config.psd1`；去明文口令与硬编码路径；**新增 `ExportDocMeta.bas` 补齐元数据装载闭环**；`-SkipList` 断点续跑；统一报告；8 类预检 + 13 项常量核对；文档与三种编码约定 |
| 二期（网页侧） | `迁移数据体检 → 迁移准备`：工具包逐文件直链下载、填表生成并下载配置（`migrate_dl.asp`，UTF-8 带 BOM、不含口令）、导入后校验状态卡与四档结论；全新站点默认落在该卡；安装完成页两步入场引导 |
| 三期 | 运维操作手册与本文分离（`README.md` 只讲怎么把事做对，开发细节移到本文件）；新增网页 `migrate_guide.asp`「分步引导」（按库内实况自动标出每一步状态与「现在该做哪一步」） |

## 9. 维护约定

1. 改任何**面向运维**的措辞时，以「完成任务优先」为准：先给怎么做与正常结果，原理放本文件。
2. 新增/改名配置项时，同步 `.bas` 常量与 `check` 的对照表（§4），否则 `check` 会失败。
3. 改 `.bas` 后确认仍为**纯 ASCII**；改 `.ps1`/`.psd1` 后确认仍有 **BOM**。
4. 网页侧新增选项卡时要同步 `js/admin_migrate.js` 的面板 id 数组（历史坑：数组写死 → 新面板点不开）。
5. 页面级「状态/默认卡」这类计算**不要放进条件块内**（历史坑：表不存在时整段跳过 → 变量永远为空）。
6. 多行 `If` 块内**不要使用单行 `If … Then … Else …`**：本引擎在该上下文会报解析错误（历史坑：`If st7 = "done" Then` 里嵌一行 `If x Then a Else b` → 整页 500，展开为块式即恢复）。
7. **Sub 只负责拼串时别忘了在 HTML 里输出**（历史坑：`AddStep` 拼了 `stepHtml` 却没写 `<%=stepHtml%>` → 步骤卡整段不显示）。
