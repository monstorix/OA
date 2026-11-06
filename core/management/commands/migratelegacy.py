"""`manage.py migratelegacy` —— 旧 Access 数据迁移的命令行入口。

把「数据迁移体检」页面里的业务动作命令化，页面与 CLI 共用
`core/legacy_migrate.py`，因此两边的计数口径、事务边界与台账写法一致。

子命令：
    status   结构体检 + 数据体检 + doc_old 统计（只读）
    convert  记者绑定修复（悬空清理 / 补绑 / 自愈 / 按台账回挂）
    import   doc_old → doc（逐行事务，写 doc_old_map 台账，可断点重跑）
    assign   给无主稿件指定有效记者

示例：
    python3 manage.py migratelegacy status --json
    python3 manage.py migratelegacy convert --dry-run
    python3 manage.py migratelegacy import --until-empty --batch 200
    python3 manage.py migratelegacy assign --reporter 12 --all-unowned --dry-run

退出码：0 正常；1 执行中有错误（如个别行迁入失败）；2 参数/结构问题。
doc_old 缺失时 `status` 正常返回（明确说明不可迁入），`import` 返回错误并以 2 退出。
本命令不执行任何 DDL：doc_old_map 由 core/migrations 建表。
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from core import legacy_migrate
from core.common import parse_ids
from core.models import OAUser


def _fmt(value) -> str:
    return "—" if value is None or value < 0 else str(value)


class Command(BaseCommand):
    help = "旧 Access 数据迁移：结构/数据体检、记者绑定修复、doc_old 迁入、无主指定"

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="cmd", required=True)

        def common(p):
            p.add_argument("--json", action="store_true", help="以 JSON 输出（供脚本消费）")
            p.add_argument("--actor", default="",
                           help="操作者标识（CLI 由系统账号决定；记录到输出/日志）")

        p_status = sub.add_parser("status", help="结构体检 + 数据体检 + doc_old 统计（只读）")
        common(p_status)

        p_convert = sub.add_parser("convert", help="记者绑定修复（可先 --dry-run）")
        p_convert.add_argument("--dry-run", action="store_true", help="只报 before 计数，不写库")
        common(p_convert)

        p_import = sub.add_parser("import", help="doc_old → doc（逐行事务 + 台账，幂等）")
        p_import.add_argument("--batch", type=int, default=200, help="每批行数（默认 200）")
        p_import.add_argument("--until-empty", action="store_true",
                              help="循环迁入直到没有待迁行")
        p_import.add_argument("--dry-run", action="store_true", help="只统计待迁行数，不写库")
        p_import.add_argument("--limit", type=int, default=None,
                              help="本次最多迁入的行数")
        common(p_import)

        p_assign = sub.add_parser("assign", help="给无主稿件指定有效记者")
        p_assign.add_argument("--reporter", type=int, required=True, help="记者（用户）ID")
        group = p_assign.add_mutually_exclusive_group(required=True)
        group.add_argument("--doc-ids", default="",
                           help="稿件 ID，逗号分隔（单批最多 500 篇）")
        group.add_argument("--all-unowned", action="store_true",
                           help="处理所有无主稿件（Reporter 为 NULL/0/不存在的用户）")
        p_assign.add_argument("--dry-run", action="store_true", help="只统计，不写库")
        common(p_assign)

    # ------------------------------------------------------------------ 入口
    def handle(self, *args, **opts):
        try:
            cmd = opts["cmd"]
            if cmd == "status":
                self._status(opts)
            elif cmd == "convert":
                self._convert(opts)
            elif cmd == "import":
                self._import(opts)
            elif cmd == "assign":
                self._assign(opts)
            else:       # argparse 已拦截，兜底
                self.stderr.write("未知子命令：%s" % cmd)
                raise SystemExit(2)
        except SystemExit:
            raise
        except Exception as exc:  # noqa: BLE001
            self.stderr.write("执行失败：%s" % exc)
            raise SystemExit(1)

    # ---------------------------------------------------------------- 工具
    def _write_json(self, payload: dict) -> None:
        self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
        self.stdout.flush()

    def _actor(self, opts) -> str:
        return opts.get("actor") or ""

    def _line(self, text: str = "") -> None:
        self.stdout.write(text)
        self.stdout.flush()

    def _fail(self, msg: str, code: int = 2) -> None:
        self.stderr.write(msg)
        self.stderr.flush()
        raise SystemExit(code)

    # ---------------------------------------------------------------- status
    def _status(self, opts):
        result = legacy_migrate.status()
        actor = self._actor(opts)
        payload = dict(result)
        payload["actor"] = actor or None
        if opts["json"]:
            self._write_json(payload)
        else:
            self._line("=" * 66)
            self._line(" 旧 Access 数据迁移 · 体检")
            self._line("=" * 66)
            self._line("[数据库] %s" % result["engine"])
            missing = result["structure"]["missing"]
            self._line("[结构] 检查 %d 项，缺失 %d 项" % (
                len(result["structure"]["checks"]), len(missing)))
            for label in missing:
                self._line("  ✗ %s" % label)
            data = result["data"]
            self._line("[数据] 稿件 %d；主记者有效 %d；缺失/悬空 %d" % (
                data["total"], data["rep_ok"], data["rep_bad"]))
            self._line("       绑定行 %s；悬空绑定 %s；缺失绑定 %s；可自愈 %s" % (
                _fmt(data["bind_rows"]), _fmt(data["bind_orphan"]),
                _fmt(data["bind_missing"]), _fmt(data["rep_heal"])))
            old = result["doc_old"]
            if not old["exists"]:
                self._line("[doc_old] 不存在：旧库迁入不可用（其余体检项正常）")
            else:
                self._line("[doc_old] 总数 %d；已迁 %d；待迁 %d；正文齐备 %d" % (
                    old["total"], old["migrated"], old["pending"], old["filled"]))
                self._line("          可回挂记者 %d；记者不可回挂 %d；已迁待修主记者 %d" % (
                    old["pending_ok"], old["pending_bad"], old["fix_count"]))
            if actor:
                self._line("[操作者] %s" % actor)
        if not result["structure"]["structure_ok"]:
            raise SystemExit(2)

    # ---------------------------------------------------------------- convert
    def _convert(self, opts):
        dry_run = bool(opts["dry_run"])
        result = legacy_migrate.convert_data(dry_run=dry_run)
        actor = self._actor(opts)
        if not result["ok"]:
            payload = {"ok": False, "dry_run": dry_run, "error": result.get("error"),
                       "msg": result.get("msg", ""), "actor": actor or None}
            if opts["json"]:
                self._write_json(payload)
            else:
                self.stderr.write(result.get("msg", ""))
                self.stderr.flush()
            raise SystemExit(2)
        payload = {"ok": True, "dry_run": dry_run,
                   "orphan": result["orphan"], "binding": result["binding"],
                   "heal": result["heal"], "reattach": result["reattach"],
                   "errors": result["errors"], "actor": actor or None}
        if opts["json"]:
            self._write_json(payload)
        else:
            before = result.get("before") or {}
            if before:
                self._line("[before] 悬空绑定 %s；缺失主记者绑定 %s；可自愈主记者 %s；主记者缺失/悬空 %s" % (
                    _fmt(before.get("bind_orphan")), _fmt(before.get("bind_missing")),
                    _fmt(before.get("rep_heal")), _fmt(before.get("rep_bad")))
            )
            if dry_run:
                self._line("dry-run：将清理悬空绑定 %s 行，补齐主记者绑定 %s 行，"
                           "自愈主记者 %s 篇，按台账回挂 %s 篇（未写库）" % (
                               _fmt(result["orphan"]), _fmt(result["binding"]),
                               _fmt(result["heal"]), _fmt(result["reattach"])))
            else:
                self._line("转换完成：清理悬空绑定 %s 行，补齐主记者绑定 %s 行，"
                           "自愈主记者 %s 篇，按台账回挂 %s 篇" % (
                               _fmt(result["orphan"]), _fmt(result["binding"]),
                               _fmt(result["heal"]), _fmt(result["reattach"])))
            if actor:
                self._line("[操作者] %s" % actor)
        if result["errors"]:
            raise SystemExit(1)

    # ---------------------------------------------------------------- import
    def _import(self, opts):
        dry_run = bool(opts["dry_run"])
        json_out = bool(opts["json"])
        actor = self._actor(opts)
        batches: list[dict] = []

        def on_batch(info: dict) -> None:
            batches.append(info)
            if json_out:
                return
            self._line("第 %d 批：迁入 %d，剩余 %d，错误 %d" % (
                info["batch"], info["migrated"], info["remaining"],
                len(info["errors"])))

        result = legacy_migrate.import_old(
            batch=opts["batch"], until_empty=opts["until_empty"],
            dry_run=dry_run, limit=opts["limit"],
            ensure_map_table=False,          # DDL 归 migrations：命令侧不建表
            on_batch=on_batch,
        )
        payload = {
            "ok": result["ok"], "dry_run": dry_run,
            "migrated": result["migrated"], "remaining": result["remaining"],
            "planned": result.get("planned"), "errors": result["errors"],
            "batches": batches, "actor": actor or None,
        }
        if not result["ok"]:
            payload["error"] = result.get("error")
            payload["msg"] = result.get("msg", "")
        if json_out:
            self._write_json(payload)
        else:
            if not result["ok"]:
                self.stderr.write(result.get("msg", ""))
                self.stderr.flush()
            elif dry_run:
                self._line("dry-run：待迁 %s 行（当前待迁总数 %s，未写库）" % (
                    _fmt(result.get("planned")), _fmt(result["remaining"])))
            else:
                self._line("迁入结束：本批/累计迁入 %d，剩余 %d，错误 %d" % (
                    result["migrated"], result["remaining"], len(result["errors"])))
                for err in result["errors"]:
                    self._line("  · %s" % err)
            if actor:
                self._line("[操作者] %s" % actor)
        if not result["ok"]:
            raise SystemExit(2)
        if result["errors"]:
            raise SystemExit(1)

    # ---------------------------------------------------------------- assign
    def _assign(self, opts):
        reporter = int(opts["reporter"])
        if reporter <= 0 or not OAUser.objects.filter(id=reporter).exists():
            self._fail("记者ID %s 在用户表中不存在" % reporter, 2)
        actor = self._actor(opts)
        dry_run = bool(opts["dry_run"])
        json_out = bool(opts["json"])

        if opts["all_unowned"]:
            if dry_run:
                assigned = legacy_migrate.count_unowned(include_invalid=True)
                bound = legacy_migrate.count_unbound_unowned(reporter)
                payload = {"ok": True, "dry_run": True, "reporter": reporter,
                           "assigned": assigned, "bound": bound,
                           "batches": [], "actor": actor or None}
                if json_out:
                    self._write_json(payload)
                else:
                    self._line("dry-run：将为 %d 篇无主稿件指定记者 %d，新增绑定 %d 行（未写库）" % (
                        assigned, reporter, bound))
                    if actor:
                        self._line("[操作者] %s" % actor)
                return

            total_assigned = total_bound = 0
            batch_index = 0
            while True:
                doc_ids = legacy_migrate.unowned_doc_ids(limit=500, include_invalid=True)
                if not doc_ids:
                    break
                result = legacy_migrate.assign_reporters(
                    doc_ids, [reporter], include_invalid=True)
                if not result["ok"]:
                    self._fail(result["msg"], 2)
                total_assigned += result["assigned"]
                total_bound += result["bound"]
                batch_index += 1
                if not json_out:
                    self._line("第 %d 批：指定 %d 篇，新增绑定 %d 行" % (
                        batch_index, result["assigned"], result["bound"]))
                if result["assigned"] == 0:
                    break
            payload = {"ok": True, "dry_run": False, "reporter": reporter,
                       "assigned": total_assigned, "bound": total_bound,
                       "batches": batch_index, "actor": actor or None}
            if json_out:
                self._write_json(payload)
            else:
                self._line("完成：指定 %d 篇，新增绑定 %d 行" % (
                    total_assigned, total_bound))
                if actor:
                    self._line("[操作者] %s" % actor)
            return

        doc_ids = parse_ids(opts["doc_ids"])
        if not doc_ids:
            self._fail("未提供有效的稿件清单（--doc-ids）", 2)
        # CLI 侧一并修复 Reporter 指向不存在用户的稿件；页面侧保持旧口径。
        result = legacy_migrate.assign_reporters(
            doc_ids, [reporter], include_invalid=True, dry_run=dry_run)
        if not result["ok"]:
            self._fail(result["msg"], 2)
        payload = {"ok": True, "dry_run": dry_run, "reporter": reporter,
                   "assigned": result["assigned"], "bound": result["bound"],
                   "actor": actor or None}
        if json_out:
            self._write_json(payload)
        else:
            if dry_run:
                self._line("dry-run：将指定 %d 篇（新增绑定 %d 行，未写库）" % (
                    result["assigned"], result["bound"]))
            else:
                self._line("完成：指定 %d 篇，新增绑定 %d 行" % (
                    result["assigned"], result["bound"]))
            if actor:
                self._line("[操作者] %s" % actor)
