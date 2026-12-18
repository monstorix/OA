# 09 · Django 能力盘点与框架债务评估

> 目的：迁移已具备上线基础，但 ASP 时代的框架思路仍有残留。本文评估「哪些 Django
> 原生能力已用好、哪些还在手写、哪些**不该**改」，避免为了「用尽框架」而引入风险。
> 数据来源：`python3 -m pytest -q tests/test_django_audit.py`（可随时复跑，数字会随代码变化）。
>
> **2026-12-18 更新**：第 0/2 节的「0 Forms / 0 cache」是 2026-11-04 基线；现已落地
> Django Forms（`core/forms.py`，覆盖账号/平台/标签/批量操作/串联单/模板工作台/稿件保存）、
> Django cache framework，以及 `schema_audit` 生成列校验与 `tools/_target.py` 目标收敛。
> RBAC 阶段 A 清理已完成：删除 `role_required` / `perm_required` 旧装饰器与
> `OAUser.role` / `common.is_editor` 别名，统一 `login_required` + `rbac` 判定。

---

## 0. 一句话结论

**数据库访问已基本 ORM 化（原生 SQL 集中在迁移工具与保存事务），真正的短板在
「请求层样板」和「运维可观测性」**——不是缺框架能力，而是缺系统性使用：

| 维度 | 评价 |
| --- | --- |
| 查询构造 | 好：`annotate`/`Subquery`/`F`/`Q` 共 35 处，检索、列表都在用 |
| 事务 | 好：18 处 `transaction.atomic`，写操作基本包在事务里 |
| 数据访问 | 可接受：68 处原生 SQL，其中 **35 处在 `legacy_migrate`**（迁移工具，页面与 `manage.py migratelegacy` 共用） |
| 表单与校验 | 弱：0 个 Django Form，全部手写 POST 解析 + 手写校验 |
| 分页 | 弱：0 个 `Paginator`，自研 `page_slice` 5 处 |
| 错误/日志 | 弱：`get_object_or_404` 0 处、`logging` 0 处（无结构化日志，生产排障靠 journal） |
| 路由反解 | 弱：68 处硬编码 `redirect("/docs/…")`，`reverse()` 仅 3 处 |

---

## 1. 已用好、不必再动的部分

- **ORM 表达力**：`Subquery(OuterRef)` 取记者名、`Q` 组合可见范围、`F` 做版本自增与排序；
  计分/检索的批量取数（`tag_map`、`collaborator_map`、`bindings`）都避免了逐行查询。
- **事务边界**：保存稿件（含版本冲突、修订记录、标签重写）在单个 `atomic()` 内，语义正确。
- **权限模型**：`rbac` + 权限目录 + 位掩码，比 `contrib.auth` 的 `Permission` 更贴合旧库
  （旧库没有 `auth_*` 表，且口令是 MD5/bcrypt 混合格式）。**不搬 `auth_*` 表**，
  但已按 2.5 借用它的接口语义（对象级 `has_perm(perm, obj)`、`user.has_perm`）。
- **模型 `managed=True`（2026-11-05 起）**：15 个模型已由 `core/migrations/0001_initial.py`
  表达，索引/约束写在 `Meta` 里；已有库首次 `migrate` 只登记状态、不改结构。
  旧站共存期担心的「migrations 改结构」问题，用 `SeparateDatabaseAndState` +
  `CREATE TABLE IF NOT EXISTS` 冻结 DDL 规避（见 HANDOVER/13 与 03 的实施记录）。

## 2. 值得迁移（按收益/风险排序）

### 2.1 高收益、低风险（建议下一轮就做）

| 项 | 现状 | 迁移到 | 收益 |
| --- | --- | --- | --- |
| 404 处理 | 手写 `Doc.objects.filter(pk=…).first()` + `render(notfound, 404)` 重复出现 | `get_object_or_404(Doc, pk=…)`（配 `handler404`） | 少 20+ 处样板，且异常路径统一 |
| 路由反解 | 68 处 `redirect("/docs/…")`、`f"/rundown/{id}/edit/"` | `reverse("docs_list")` / `redirect("docs_edit", doc_id=…)` | 改路由不再全库搜字符串；带参数的 URL 不易拼错 |
| 日志 | 无 `logging`，异常只回显给用户 | `logging.getLogger("oa.<模块>")`，配置 `LOGGING` 输出到 stderr（journal 收集） | 生产排障可追溯；与 gunicorn 日志同一出口 |

### 2.2 中等收益（做完 2.1 后评估）

| 项 | 现状 | 迁移到 | 说明 |
| --- | --- | --- | --- |
| 分页 | 自研 `page_slice/clamp_page/total_pages_of` 各页复用 | `django.core.paginator.Paginator` + `get_page()` | 边界条件（空结果、越界页）已由框架保证；迁移点 5 处，模板沿用现有分页 partial |
| 批量写入 | `migrate` 导入、标签批量挂接逐条 `execute` | `bulk_create(ignore_conflicts=True)` / `bulk_update` | 迁移 2 万条时可显著提速；表已 `managed=True`，复合主键表的批量写也已验证 |
| 关联取数 | 0 处 `select_related/prefetch_related` | 列表页按需加 `select_related("…")` | 目前靠 `Subquery` 规避了 N+1，但新增关联字段时容易退回 N+1，建议先测量再改 |

### 2.3 需要试点、不宜全量

- **Django Forms / ModelForm**：目前 0 使用，全部手写解析与校验（如 `username_error`、
  `password_error`、`parse_date`）。全量重写风险高（表单交互定制多、错误文案要与旧站一致）。
  **建议只对「用户管理」「标签维护」「站点设置」这三类简单表单试点**，验证
  `Form.clean_*` + 模板渲染的收益，再决定是否推广到稿件编辑。
- **CBV（ListView/CreateView）**：`views.generic` 仅 1 处。列表页的筛选、排序、批量操作
  与模板强耦合，改成 CBV 收益有限、改动面大。**保持 FBV**。

### 2.4 明确不建议（旧站下线后重新评估）

> 2026-11-04 更新：旧站将提前下线，「共表共存」这一条约束已解除。下表理由随之变化，
> 但**结论暂不改**——先按 08 的 D3 完成去旧站化，再逐项评估（新环境一键建库是
> migrations 的唯一实质收益，当前部署流程已由 `install` + `dbindex` 覆盖）。

| 项 | 原理由（已变化的部分） | 新结论 |
| --- | --- | --- |
| 迁到 `migrations` | 与旧站共表、DDL 靠 `dbindex`/`searchsync` | **阶段 1 已完成（2026-11-05，MariaDB）**：`GeneratedField`、`CompositePrimaryKey`（5.2 新增）、外键、`CheckConstraint`、`Meta.indexes` 已原生表达；FULLTEXT 写冻结 DDL。PostgreSQL 18 侧也已演练验证（见 13 文档）。`inspectdb` 对迁移后的 PG 库能正确反推复合主键与外键。**2026-11-06 起 bigram/FULLTEXT 已随 0004 删除** |
| 迁到 `contrib.auth`（**表结构**） | 旧库无 `auth_*` 表，口令 MD5/bcrypt 混合 | 不搬表：会引入 5 张 `auth_*`/`contenttypes` 表，与本项目自建的 `OAUser` / 权限目录重复。**但它的接口设计值得借**，见 2.5 |
| 用 `permission_required` | 自研权限目录 + `rbac.has_perm` / `require_perm`（旧 `perm_required` 已删除） | 与旧站无关，**保持不建议** |

### 2.5 借鉴 `contrib.auth` 的设计（不搬表，只借语义）

Django 权限系统的价值不只在实现，更在这套约定——我们按「能借就借」处理：

| 设计 | 我们的对应 | 状态 |
| --- | --- | --- |
| 权限命名 `app.action_model` | 权限目录已是 `docs.edit.own` 这类「资源.动作.范围」 | ✅ 已一致 |
| 模板上下文 `perms` | 注入 `permissions` 集合，`{% if 'docs.delete' in permissions %}` | ✅ 已一致 |
| `Group` 组合权限 | 身份组（admin/editor/reporter + 自定义） | ✅ 已一致 |
| `has_perm(user, perm, obj=None)` **对象级** | 本轮补齐：`rbac.has_perm(user, perm, obj)`，`docs.edit.*` 走 `scope.can_edit` | ✅ 新增 |
| `user.has_perm(perm, obj)` / `has_perms([...])` | 本轮补齐：`OAUser` 加对象方法；匿名占位对象恒 False | ✅ 新增 |
| `PermissionDenied` + `handler403` | 管理页抛 `PermissionDenied` → 品牌 403；列表内操作保留 `?denied=` 提示（按场景分工） | ✅ 2026-11-04（见 4.5） |
| 模型级默认四件套（add/change/delete/view） | 我们的目录更细（`docs.edit.own`/`any`、`docs.tag`、`scores.edit`） | 无需对齐 |

**已实施（2026-11-04）**：页面级拒绝改为 `raise PermissionDenied` + 品牌 403 页，
配合 `require_perm(..., raise_exception=True)`；列表内操作仍用 `?denied=` 重定向提示，
避免批量动作中途跳出页面。两类语义按场景分工，细节见 4.5 第 7 项。

## 3. 数据库层专项（68 处原生 SQL 的去向）

| 位置 | 数量 | 判断 |
| --- | --- | --- |
| `legacy_migrate.py` | 35 | **保留**：数据迁移/体检工具，动态 DDL 与批量修复用 SQL 更直接；入口为 `manage.py migratelegacy`（页面已退役） |
| `docs_edit.py` | 12 | **部分可迁移**：保存事务里的 `INSERT … ON DUPLICATE`、版本自增可用 ORM 表达，但生成列与并发控制需谨慎，建议单点试点 |
| `docform_views.py` / `tags_views.py` / `docs_list.py` 等 | 21 | 多为「批量插入关联表」，可改 `bulk_create(ignore_conflicts=True)` |
| `rbac.py` / `sysinfo.py` / `search_index.py` | 7 | **保留**：`information_schema` 探测、`SHOW INDEX`、`MATCH … AGAINST` 本就没有 ORM 对应 |

## 4. 建议的推进顺序（第一批已于 2026-11-04/05 完成）

1. **2.1 三项**（404 / reverse / logging）——机械改动，回归可全覆盖，一次提交；
2. **分页统一到 Paginator**——影响 5 个列表页，靠 `regress pages` 兜底；
3. **批量写入**——先用 `migrate` 的 2 万条导入测一次耗时，再替换；
4. **Forms 试点**——只动「用户管理」一个页面，评估后再议；
5. 每次改动后跑 `python3 tools/regress.py` + `python3 tools/ui_check.py`。

## 4.5 推进路线与状态（2026-11-04 起）

按「收益 ÷ 风险」排序，逐项独立提交、每项跑 `regress` + `ui_check`：

| # | 迁移项 | 现状 | 状态 |
| --- | --- | --- | --- |
| 1 | **路由反解**：硬编码路径 → `reverse()` | 已完成 41 处（11 个文件：静态路径 + 静态 query）；剩 11 处是含变量的 f-string 与三元表达式，风险高于收益，暂留 | ✅ 2026-11-04 |
| 2 | **404/500 统一**：手写 404 页 → `Http404` + 品牌 `handler404/500` | 6 处已改；新增品牌 500 页；删除失效模板 `docs/notfound.html` | ✅ 2026-11-04 |
| 3 | **日志**：`logging.getLogger("oa.*")` + `LOGGING` 输出 stderr | 已完成：`oa` 命名空间 + `django.request`；保存失败/口令升级失败已接 `logger.exception/warning`；生产即 `journalctl -u oa` | ✅ 2026-11-04 |
| 4 | **分页**：自研 `page_slice` → `Paginator` | 新增 `common.paginate()`（内部 `Paginator.get_page`），4 个列表页各 3–4 行样板收敛为 1 行；**注意** `get_page(0)` 会夹到末页，已归一回首页 | ✅ 2026-11-04 |
| 5 | **批量写入**：`bulk_create(ignore_conflicts=True)` | 已完成「批量挂接」：N 篇从 N 次往返变 1 次，同类标签清理也改为集合删除。**保留**：`tags_views` 已是 `executemany`；计分保存的 upsert 与 `migrate` 的运维 SQL 收益/风险不符，暂不动 | ✅（部分）2026-11-04 |
| 6 | **Forms 试点**：用户管理页 | 已完成：`core/forms.py` 的 `UserCreateForm` 接管新建校验（空值文案与迁移前一致），视图只处理成功分支；模板未改 | ✅ 2026-11-04 |
| 7 | **PermissionDenied + handler403** | 已完成：管理页（roles/users/migrate）改抛 `PermissionDenied` → 品牌 403；列表内操作保留重定向提示（两种语义按场景分工）；`django.request` 提到 ERROR，403 由 `oa.authz` 记一行审计（无栈） | ✅ 2026-11-04 |
| 8 | **数据库引擎与原生结构** | 阶段 1：15 表 `managed=True` + `0001_initial`（冻结 DDL），已有库 `migrate` 零结构变更；阶段 2 前完成 upsert/序列改造 | ✅ 阶段 1 2026-11-05（PostgreSQL 未切） |

### 本轮已完成的结论（供后续参考）

| 结论 | 落点 |
| --- | --- |
| 稿件可见范围统一为 `scope`（own/group/all），覆盖列表/检索/预览/计分 | `core/scope.py`、`rbac` 权限 `search.scope.*` |
| 只读他人稿：列表按 `can_edit` 切换「编辑/阅读」，预览弹框抽公共件 | `scope.can_edit`、`partials/preview_dialog.html` |
| 检索：`DocPlain` + `pg_trgm`（MariaDB bigram 已退役） | `core/search_index.py` |
| 索引：`dbindex` 管理 4 个关键索引 | `manage.py dbindex` |
| 口令：MD5 惰性 rehash + 审计 + 策略 8-64 + 登录限速 | `core/auth.py`、`manage.py pwdaudit` |
| 权限接口：借 `contrib.auth` 的对象级 `has_perm(perm, obj)` 与 `user.has_perm` | `core/rbac.py`、`core/models.py` |
| 低频一次性操作命令化：旧 Access 迁移 GUI → `manage.py migratelegacy`（页面共用业务层，写操作带 `--dry-run`、按台账幂等） | `core/legacy_migrate.py`、`core/management/commands/migratelegacy.py` |

## 5. 前端（BS6）结论

- `tests/test_frontend_bs6.py`（原 fe_audit 脚本已迁入并退役）覆盖四类红线：BS5 禁用类
  （含 BS4 时代的 `form-group`/`custom-*`/`input-group-append`/`float-left`/`sr-only` 等）、
  BS4 间距类、Bulma `is-*`/`has-*`、BS4 `data-toggle/data-target/data-dismiss` 属性；
  **当前全部为 0**。
- `data-bs-toggle="dialog|drawer|menu"` 是 BS6 的新 API（不再是 `modal`/`offcanvas`），
  项目已在用原生语义，无需改。
- 剩下的「未知类」报告项均为 JS 选择器锚点（`bo-cb`、`rdx-*` 等），非样式缺失。
