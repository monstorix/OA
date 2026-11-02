# OA 迁移项目 HANDOVER

- 更新时间：2026-11-02
- 仓库：`/home/monstorix/Git/OA`
- 分支：`feature/django-v2`
- 当前提交：`4e9d275 refactor(v2): 稿件编辑页之外的页面迁移到 Bootstrap 6`
- 新栈目录：`v2/`（Django 5.2 + Python 3.14）
- 数据库：与旧 ASP 站共用的 MariaDB 旧库，零建表、零迁移

## 一句话状态

模块迁移和前端 Bootstrap 6 重构已基本完成；唯一仍使用旧 `base.html` / Bulma / Lucide 的页面是稿件编辑页 `v2/templates/docs/form.html`。另有审播单打印页 `docform/print.html` 已改用 Bootstrap 样式，但仍加载旧 `ui.js` 仅用于 `uiConfirm`。UX 复盘报告已完成，导航分组、页面骨架、标签工作台、审播单/串联单拣选与打印工具栏等结构性改造已落地。

## 三大任务

| 任务 | 目标 | 当前状态 |
| --- | --- | --- |
| 1. 模块迁移 | 对照旧 ASP 功能做规范 Python 实现，避免功能损失，同时去掉旧 ASP 维护包袱 | 功能面基本完成；编辑页后端完成、UI 待迁移 |
| 2. UX 复盘 | 梳理信息架构、页面骨架、按钮层级与三条核心工作流的不合理之处 | 复盘报告完成，P0/P1 结构改造大部分已实施 |
| 3. 前端重构 | 用 Bootstrap 6 标准组件替代 Bulma 与早期自定义组件 | 除稿件编辑页外，页面已全部切换 |

详细拆解见：

- [01-任务与进度.md](./01-任务与进度.md)
- [02-架构与约定.md](./02-架构与约定.md)
- [03-验证与后续.md](./03-验证与后续.md)

## 现有专题报告

- [UX复盘与重构建议.md](../UX复盘与重构建议.md)
  - 旧站入口盘点、信息架构问题、四种页面原型、标签/审播单/串联单工作流、优先级建议。
- [前端框架迁移可行性报告.md](../前端框架迁移可行性报告.md)
  - Foundation / Bootstrap / 保留 Bulma 的对比、迁移路径与风险。
- Bootstrap 6 官方 LLM 参考：`https://getbootstrap.com/llms-full.txt`

当前这两个报告文件在 Git 中仍是未跟踪状态，内容已保存在仓库根目录。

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

## 最关键的下一步

1. 迁移 `v2/templates/docs/form.html` 到 `base_bs6.html`，保留 WangEditor、修订记录、编辑锁、冲突处理等既有逻辑。
2. 将 `v2/templates/docform/print.html` 的 `ui.js` 引用替换为 `bs_ui.js`（或补上原生确认对话框）。
3. 在浏览器中验收编辑页及其保存/冲突/打印链路。
4. 确认没有页面再引用旧资产后，删除 `base.html`、Bulma、Lucide、`ui.js`、`pagination.html` 与 `app_nav.js`，并清理 `app.css` 中仅供旧导航使用的样式。
5. 提交编辑页迁移与遗留清理。
