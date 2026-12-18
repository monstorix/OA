"""旧库迁入引导（命令行）：清单 + 目标库信息 + doc_old 状态 + 可选的配置文件生成。

对应旧站 `migrate_guide.asp` + `migrate_dl.asp`，但按「外域引导归 CLI」的取向实现：
- 引导内容不占前端页面，`manage.py` 一条命令给出全部信息；
- 生成的配置片段**不含口令**（口令在离线工具包运行时输入或走环境变量）；
- 迁入动作由 `manage.py migratelegacy`（status/convert/import/assign）承接，
  写操作支持 `--dry-run`，此处只负责铺路。
"""

from __future__ import annotations

import json
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection

OK = "\033[32m✓\033[0m"
BAD = "\033[31m✗\033[0m"
WARN = "\033[33m!\033[0m"


class Command(BaseCommand):
    help = "旧库迁入引导：离线工具包清单、目标库信息（不含口令）、doc_old 状态"

    def add_arguments(self, parser):
        parser.add_argument("--write", default="", metavar="PATH",
                            help="把目标库配置片段写到指定文件（PowerShell psd1，不含口令）")
        parser.add_argument("--json", action="store_true", help="以 JSON 输出（供脚本消费）")

    # ---------------------------------------------------------------- 数据
    def _db_info(self) -> dict:
        db = settings.DATABASES["default"]
        return {
            "host": db.get("HOST") or "localhost",
            "port": str(db.get("PORT") or "5432"),
            "database": db.get("NAME"),
            "user": db.get("USER"),
            "password": "",          # 有意留空：口令不进文件
        }

    def _doc_old_state(self) -> dict:
        from core.models import DocOldMap

        tables = set(connection.introspection.table_names())
        state = {"doc_old": "doc_old" in tables, "doc_old_map": "doc_old_map" in tables,
                 "rows": 0, "with_content": 0, "migrated": 0}
        if state["doc_old_map"]:
            state["migrated"] = DocOldMap.objects.count()
        with connection.cursor() as cur:
            if state["doc_old"]:
                cur.execute("SELECT COUNT(*) FROM doc_old")
                state["rows"] = int(cur.fetchone()[0] or 0)
                old_cols = {
                    field.name
                    for field in connection.introspection.get_table_description(cur, "doc_old")
                }
                if "DocContent" in old_cols:
                    content = connection.ops.quote_name("DocContent")
                    cur.execute(
                        "SELECT COUNT(*) FROM doc_old WHERE {c} IS NOT NULL AND {c} <> ''"
                        .format(c=content)
                    )
                    state["with_content"] = int(cur.fetchone()[0] or 0)
        return state

    # ---------------------------------------------------------------- 片段
    def _snippet(self, info: dict) -> str:
        return """@{
    # 由 `manage.py migrate_guide --write` 生成；**不含口令**，
    # 运行时由工具包提示输入，或设置环境变量 PGPASSWORD。
    DbHost     = '%(host)s'
    DbPort     = '%(port)s'
    DbName     = '%(database)s'
    DbUser     = '%(user)s'
    DbPassword = ''
    DocTable   = 'doc_old'
    MapTable   = 'doc_old_map'
}
""" % info

    # ---------------------------------------------------------------- 入口
    def handle(self, *args, **opts):
        info = self._db_info()
        state = self._doc_old_state()

        if opts["json"]:
            payload = {"db": info, "doc_old": state,
                       "write": opts["write"] or None}
            if opts["write"]:
                with open(opts["write"], "w", encoding="utf-8") as fh:
                    fh.write(self._snippet(info))
            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
            return

        out = self.stdout.write
        out("=" * 68)
        out(" 旧库数据迁入引导")
        out("=" * 68)

        out("\n[目标库]（口令不落盘，工具包运行时输入）")
        out("  主机  %s:%s" % (info["host"], info["port"]))
        out("  库名  %s" % info["database"])
        out("  账号  %s" % info["user"])

        out("\n[离线工具包 · 5 步]（在装有 Access + Word 的 Windows 机器上执行）")
        steps = [
            ("① 库内过渡迁移", "DataMigrate.bas（在旧库副本上跑：补 Reporter/modder/status）"),
            ("② 导出正文", "ExportOLE.bas → D:\\Migrate\\ExportedFiles\\<id>.doc"),
            ("③ 导出元数据", "ExportDocMeta.bas → meta_report.txt"),
            ("④ 导入元数据", "migrate.cmd meta（写入 doc_old 的标题/记者/日期等）"),
            ("⑤ 转换并导入正文", "migrate.cmd convert（生成 HTML 正文并回填 doc_old）"),
        ]
        for name, detail in steps:
            out("  %-18s %s" % (name, detail))
        out("  说明：工具包目录见旧仓库 `migrate/`（README.md 有完整参数与排错）。")

        out("\n[当前 doc_old 状态]")
        if not state["doc_old"]:
            out("  %s doc_old 表尚未创建" % WARN)
            out("      → 由离线工具包第 ④ 步创建；结构差异可用 "
                "`manage.py migratelegacy status` 查看")
        else:
            out("  %s doc_old 行数 %d（其中有正文 %d）" % (OK, state["rows"], state["with_content"]))
            if state["rows"] and not state["with_content"]:
                out("  %s 有元数据但没有正文：先跑工具包第 ⑤ 步再迁入" % WARN)
        if state["doc_old_map"]:
            out("  %s doc_old_map 已迁入 %d 条（迁入是幂等的，可重复执行）" % (OK, state["migrated"]))
        else:
            out("  %s doc_old_map 尚未建立（应由 migrations 创建，先跑 "
                "`manage.py migrate`）" % WARN)

        out("\n[迁入]（命令行，先加 --dry-run 核对，确认后再去掉）")
        out("  manage.py migratelegacy import --batch 200 --until-empty")

        if opts["write"]:
            with open(opts["write"], "w", encoding="utf-8") as fh:
                fh.write(self._snippet(info))
            out("\n[已生成] %s（PowerShell psd1，口令留空）" % opts["write"])
        else:
            out("\n提示：加 `--write migrate.local.psd1` 可生成给工具包用的配置片段（不含口令）。")
