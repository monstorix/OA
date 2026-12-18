"""`manage.py dbport` —— 数据库可移植性盘点 / 快照 / 跨引擎恢复。

子命令：
    audit      结构盘点 + 模型漂移 + 换引擎阻塞项（只读，可在生产跑）
    fingerprint 业务表结构指纹（migrate 前后比对，只读）
    snapshot   导出结构、数据与校验清单（只读，一致性快照）
    restore    把快照灌进 PostgreSQL 并校验（演练目标库）
    verify     对已有 PostgreSQL 目标库重算校验和

示例（详见 HANDOVER/13-数据库引擎研判.md）：

    python3 manage.py dbport audit --deep
    python3 manage.py dbport snapshot --out /tmp/oa-snap
    python3 manage.py dbport restore --from /tmp/oa-snap \
        --dsn "host=127.0.0.1 dbname=oa_pg user=oa password=…" --schema poc --drop
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from core import dbport


class Command(BaseCommand):
    help = "数据库可移植性盘点 / 快照 / 跨引擎恢复（MariaDB → PostgreSQL）"

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="cmd", required=True)

        p_audit = sub.add_parser("audit", help="结构盘点（只读）")
        p_audit.add_argument("--deep", action="store_true",
                             help="额外扫描零日期与 NUL 字符（会多跑几条全表查询）")
        p_audit.add_argument("--json", dest="json_out", metavar="FILE",
                             help="把完整报告写成 JSON")

        p_fp = sub.add_parser("fingerprint", help="业务表结构指纹（只读）")
        p_fp.add_argument("--tables", help="只看这些表（逗号分隔）")
        p_fp.add_argument("--json", dest="json_out", metavar="FILE")

        p_snap = sub.add_parser("snapshot", help="导出一致性快照（只读）")
        p_snap.add_argument("--out", required=True, help="输出目录")
        p_snap.add_argument("--tables", help="只导出这些表（逗号分隔）")
        p_snap.add_argument("--exclude", default="",
                            help="额外排除的表（逗号分隔）")

        p_restore = sub.add_parser("restore", help="恢复到 PostgreSQL 并校验")
        p_restore.add_argument("--from", dest="snap", required=True, help="快照目录")
        p_restore.add_argument("--dsn", required=True, help="libpq 连接串")
        p_restore.add_argument("--schema", default="public", help="目标 schema")
        p_restore.add_argument("--drop", action="store_true",
                               help="先删同名的目标表（仅清单内表）")
        p_restore.add_argument("--copy-generated", action="store_true",
                               help="生成列按普通列原样复制源库历史值"
                                    "（旧库生成值跨版本不一致时用；只读灰度推荐）")
        p_restore.add_argument("--json", dest="json_out", metavar="FILE")

        p_verify = sub.add_parser("verify", help="校验已有 PostgreSQL 目标库")
        p_verify.add_argument("--from", dest="snap", required=True, help="快照目录")
        p_verify.add_argument("--dsn", required=True, help="libpq 连接串")
        p_verify.add_argument("--schema", default="public", help="目标 schema")
        p_verify.add_argument("--json", dest="json_out", metavar="FILE")

    def handle(self, *args, **opts):
        cmd = opts["cmd"]
        if cmd in ("audit", "fingerprint", "snapshot"):
            # 这三个子命令读的是旧 MariaDB 冷归档；manage.py 默认已切 PG，
            # 不加 --settings 会误连生产 PG，因此显式拦下并给出正确入口。
            from django.conf import settings
            from django.db import connection

            if connection.vendor != "mysql":
                raise CommandError(
                    "dbport %s 读取旧 MariaDB 冷归档，请显式加 "
                    "--settings=oa.settings（当前 settings：%s）"
                    % (cmd, settings.SETTINGS_MODULE)
                )
        if cmd == "audit":
            report = dbport.audit(deep=opts["deep"])
            for line in dbport.audit_lines(report):
                self.stdout.write(line)
            if opts.get("json_out"):
                self._write_json(opts["json_out"], report)
            return

        if cmd == "fingerprint":
            tables = [t.strip() for t in (opts.get("tables") or "").split(",") if t.strip()]
            result = dbport.fingerprint(tables or None)
            self.stdout.write("源库：%s / %s" % (result["engine"], result["database"]))
            for name in sorted(result["tables"]):
                self.stdout.write("  %-16s %s" % (name, result["tables"][name][:16]))
            self.stdout.write("合计 %d 表 · digest %s" % (
                len(result["tables"]), result["digest"]))
            if opts.get("json_out"):
                self._write_json(opts["json_out"], result)
            return

        if cmd == "snapshot":
            tables = [t.strip() for t in (opts.get("tables") or "").split(",") if t.strip()] or None
            exclude = tuple(t.strip() for t in (opts.get("exclude") or "").split(",") if t.strip())
            manifest = dbport.snapshot(
                opts["out"], tables=tables, exclude=exclude,
                progress=self.stdout.write)
            self.stdout.write()
            self.stdout.write("快照完成：%d 表 / %d 行 / %.1fs → %s" % (
                manifest["totals"]["tables"], manifest["totals"]["rows"],
                manifest.get("elapsed_s", 0), opts["out"]))
            return

        if cmd == "restore":
            result = dbport.restore_pg(
                opts["snap"], opts["dsn"], schema=opts["schema"],
                drop=opts["drop"], copy_generated=opts["copy_generated"])
            self._print_restore(result)
            if opts.get("json_out"):
                self._write_json(opts["json_out"], result)
            if not result["ok"]:
                raise CommandError("恢复后校验未通过，见上表")
            return

        if cmd == "verify":
            result = dbport.verify_pg(opts["snap"], opts["dsn"],
                                      schema=opts["schema"])
            self._print_verify(result)
            if opts.get("json_out"):
                self._write_json(opts["json_out"], result)
            if not result["ok"]:
                raise CommandError("校验未通过")
            return

        raise CommandError("未知子命令：%s" % cmd)

    # ------------------------------------------------------------------
    def _print_restore(self, result: dict) -> None:
        self.stdout.write("恢复阶段耗时（秒）：" + "  ".join(
            "%s=%.2f" % (k, v) for k, v in result["phases_s"].items()))
        self.stdout.write()
        self._print_verify(result["verify"])
        self.stdout.write()
        self.stdout.write("序列（目标库下一个可用编号，期望 = 旧库 AUTO_INCREMENT）：")
        for item in result.get("sequences_next", []):
            self.stdout.write("  · %-16s %-8s %s" % (
                item["table"], item["next"], "✓" if item["ok"] else "✗"))
        if result.get("nul_sanitized"):
            self.stdout.write()
            self.stdout.write("⚠ 目标库不接受 NUL 字符：已清洗 %d 行（有损，需业务确认源数据）"
                  % result["nul_sanitized"])
        if result.get("trigram_indexes"):
            self.stdout.write("FULLTEXT 替代（pg_trgm GIN）：")
            for item in result["trigram_indexes"]:
                self.stdout.write("  · %s.%s ← %s" % (item["table"], item["column"], item["index"]))
        for item in result.get("trigram_skipped", []):
            self.stdout.write("⚠ 未建 %s.%s（%s）：%s" % (
                item["table"], item["column"], item["name"], item["error"]))
        if result.get("trigram_warning"):
            self.stdout.write("⚠ %s" % result["trigram_warning"])
        self.stdout.write()
        self.stdout.write("总耗时 %.1fs" % result["elapsed_s"])

    def _print_verify(self, verify: dict) -> None:
        self.stdout.write("%-16s %8s %8s  %-10s %s" % (
            "表", "行数", "期望", "存储列校验", "含生成列校验"))
        for t in verify["tables"]:
            self.stdout.write("%-16s %8d %8d  %-10s %s" % (
                t["table"], t["rows"], t["expected_rows"],
                "✓" if t["stored_digest_ok"] else "✗",
                "✓" if t["full_digest_ok"] else "✗（生成列重算有差异）"))
        self.stdout.write("合计 %d 表 / %d 行；%s" % (
            len(verify["tables"]),
            sum(t["rows"] for t in verify["tables"]),
            "全部一致" if verify["ok"] else "存在不一致"))
        if verify.get("sequences"):
            self.stdout.write("序列：%s" % (
                "全部对齐" if verify.get("sequences_ok") else "有偏差"))
            for item in verify["sequences"]:
                if not item["ok"]:
                    self.stdout.write("  · %-16s 实际 %s / 期望 %s" % (
                        item["table"], item["next"], item["expected"]))
        full = "（全表）" if verify.get("generated_full_scan") else ""
        for g in verify.get("generated", []):
            if g["mismatch_count"]:
                self.stdout.write("生成列比对%s %s：%d 行中 %d 处不一致（前 10 条）" % (
                    full, g["table"], g["checked"], g["mismatch_count"]))
                for m in g["mismatches"][:10]:
                    self.stdout.write("  · pk=%s %s 源=%s 目标=%s" % (
                        m["pk"], m["column"], m["source"], m["target"]))
        if verify.get("generated"):
            self.stdout.write("生成列比对%s：%s" % (
                full, "全部一致" if verify.get("generated_ok") else "有差异"))

    def _write_json(self, path: str, data: dict) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        self.stdout.write("JSON 报告：%s" % path)
