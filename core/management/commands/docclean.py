#!/usr/bin/env python3
"""稿件二次清洗命令：扫描（只读）、清洗（逐批人工确认）、回滚。

用法：
    manage.py docclean scan                        # 全部未删除稿件，阈值 10
    manage.py docclean scan --json --min-score 0   # 机器可读，含全部稿件
    manage.py docclean scan --csv /tmp/clean.csv --limit 1000
    manage.py docclean scan --ids 1,2,3 --json

    # 只读预览（默认 dry-run，不改任何数据）
    manage.py docclean apply --ids 12,34
    # 逐批写入：--ids 为人工确认后的批次；--mode repair 才启用 B 级修复
    manage.py docclean apply --ids 12,34 --mode repair --commit --json
    # 按台账回滚
    manage.py docclean rollback --log 17 --commit --json

范围口径：回收站（`deleted_at` 非空）永不纳入；冷库（`pool=1`）纳入。
批量批准只走 `--ids`，不提供按分数自动批处理。
"""

from __future__ import annotations

import csv
import getpass
import json
from datetime import datetime

from django.db import transaction
from django.db.models import F, Q
from django.core.management.base import BaseCommand, CommandError

from core import dataclean
from core.models import Doc, DocCleanLog, DocRevision

FIELDS = ("id", "DocTitle", "DocContent", "DocPlain", "reporter_id", "gjdata", "status")
OPERATOR_MAX = 50       # DocCleanLog.operator 字段长度
REV_EDITOR_NAME = "系统-清洗"


def _now() -> datetime:
    return datetime.now()


def _operator(options) -> str:
    name = (options.get("operator") or "").strip() or getpass.getuser()
    return name[:OPERATOR_MAX]


def _parse_ids(raw: str) -> list[int]:
    try:
        ids = [int(part.strip()) for part in (raw or "").split(",") if part.strip()]
    except ValueError as exc:
        raise CommandError("--ids 需为逗号分隔的数字：%s" % raw) from exc
    return ids


def _rules_text(removed: dict[str, int]) -> str:
    return ",".join(sorted(removed))


def _removed_note(removed: dict[str, int]) -> str:
    return "、".join("%s×%d" % (code, count)
                     for code, count in sorted(removed.items()))


def _wants_ver_bump(before: str, after: str) -> bool:
    """与编辑页同口径：只有纯文本变化才涨版并写修订。"""
    return dataclean.plain_text(before) != dataclean.plain_text(after)


class Command(BaseCommand):
    help = "二次清洗：扫描、清洗（默认预览）与按台账回滚"

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)

        scan = sub.add_parser("scan", help="只读扫描稿件正文")
        scan.add_argument("--json", action="store_true", help="输出 JSON")
        scan.add_argument("--csv", metavar="PATH", help="输出 CSV 到指定文件")
        scan.add_argument("--min-score", type=float, default=10.0,
                          help="只报告分数不低于该值的稿件（默认 10）")
        scan.add_argument("--limit", type=int, default=0, help="最多扫描多少篇")
        scan.add_argument("--ids", default="", help="只扫这些 id（逗号分隔）")
        scan.add_argument("--include-deleted", action="store_true",
                          help="包含回收站中的稿件")

        apply = sub.add_parser("apply", help="清洗正文（默认 dry-run，--commit 才写库）")
        apply.add_argument("--ids", required=True,
                           help="只清洗这些 id（逗号分隔，逐批人工确认）")
        apply.add_argument("--mode", choices=dataclean.MODES, default="safe",
                           help="safe=仅 A 级（默认）；repair=A+B 级")
        apply.add_argument("--commit", action="store_true", help="真正写库")
        apply.add_argument("--json", action="store_true", help="输出 JSON")
        apply.add_argument("--operator", default="", help="执行者（默认当前系统用户）")

        rollback = sub.add_parser("rollback", help="按清洗台账回滚（默认 dry-run）")
        rollback.add_argument("--log", type=int, required=True, dest="log_id",
                              help="清洗台账 id")
        rollback.add_argument("--commit", action="store_true", help="真正写库")
        rollback.add_argument("--json", action="store_true", help="输出 JSON")
        rollback.add_argument("--operator", default="", help="执行者（默认当前系统用户）")

    def handle(self, *args, **options):
        try:
            action = options["action"]
            if action == "scan":
                return self._scan(options)
            if action == "apply":
                code = self._apply(options)
                if code:
                    raise SystemExit(code)
                return 0
            return self._rollback(options)
        except (SystemExit, CommandError):
            raise
        except Exception as exc:  # noqa: BLE001
            self.stderr.write("执行失败：%s" % exc)
            raise SystemExit(1)

    # ------------------------------------------------------------------ scan
    def _scan(self, options):
        qs = Doc.objects.all()
        ids = _parse_ids(options["ids"])
        if ids:
            # 显式指定 id 时不受回收站过滤影响，扫的就是用户点名的稿件
            qs = qs.filter(id__in=ids)
        elif not options["include_deleted"]:
            qs = qs.filter(Q(deleted_at__isnull=True))
        qs = qs.order_by("id")
        if options["limit"]:
            qs = qs[: options["limit"]]

        threshold = options["min_score"]
        scanned = 0
        rows = []
        for doc in qs.values_list(*FIELDS).iterator(chunk_size=500):
            scanned += 1
            doc_id, title, content, plain, reporter, gjdate, status = doc
            score, hits = dataclean.analyze_doc(content, plain)
            if score < threshold:
                continue
            rows.append({
                "id": doc_id,
                "score": score,
                "title": (title or "")[:40],
                "reporter": reporter,
                "gjdate": gjdate.strftime("%Y-%m-%d") if gjdate else None,
                "status": status,
                "rules": dataclean.summarize(hits),
                "samples": [hit.sample for hit in hits[: dataclean.MAX_SAMPLES]],
            })

        rows.sort(key=lambda item: (-item["score"], item["id"]))
        if options["csv"]:
            self._write_csv(options["csv"], rows)
        if options["json"]:
            self.stdout.write(json.dumps({
                "scanned": scanned,
                "suspicious": len(rows),
                "threshold": threshold,
                "rows": rows,
            }, ensure_ascii=False))
            return 0

        self.stdout.write("扫描 %d 篇，可疑 %d 篇（score >= %g）"
                          % (scanned, len(rows), threshold))
        for row in rows[:20]:
            rules = ",".join(sorted(row["rules"]))
            self.stdout.write("  %-6s %-4g %-6s %-12s %s"
                              % (row["id"], row["score"],
                                 row["gjdate"] or "-", rules, row["title"]))
            if row["samples"]:
                self.stdout.write("         %s" % row["samples"][0])
        if len(rows) > 20:
            self.stdout.write("  … 另有 %d 篇（用 --csv 导出全量）" % (len(rows) - 20))
        if options["csv"]:
            self.stdout.write("CSV 已写入 %s" % options["csv"])
        return 0

    @staticmethod
    def _write_csv(path, rows):
        with open(path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["doc_id", "score", "title", "reporter",
                             "gjdate", "status", "rules", "sample"])
            for row in rows:
                writer.writerow([
                    row["id"], row["score"], row["title"], row["reporter"] or "",
                    row["gjdate"] or "", row["status"] or "",
                    ",".join(sorted(row["rules"])),
                    row["samples"][0] if row["samples"] else "",
                ])

    # ----------------------------------------------------------------- apply
    def _apply(self, options):
        ids = _parse_ids(options["ids"])
        if not ids:
            raise CommandError("--ids 不能为空：批量批准按批次人工确认")
        mode = options["mode"]
        commit = options["commit"]
        operator = _operator(options)

        # 范围：回收站永久排除；冷库（pool=1）正常纳入
        rows_qs = list(
            Doc.objects.filter(id__in=ids)
            .values("id", "DocContent", "ver", "deleted_at")
            .order_by("id")
        )
        found = {row["id"] for row in rows_qs}
        missing = sorted(set(ids) - found)
        deleted = [row["id"] for row in rows_qs if row["deleted_at"] is not None]
        live = [row for row in rows_qs if row["deleted_at"] is None]

        rows = []
        skipped = len(deleted)
        errors: list[str] = []
        for item in live:
            if commit:
                try:
                    row = self._commit_one(item["id"], mode, operator)
                except Exception as exc:  # noqa: BLE001
                    errors.append("稿件 %s：%s" % (item["id"], exc))
                    continue
                if row is None:
                    skipped += 1
                    continue
                rows.append(row)
            else:
                row = self._preview_one(item, mode)
                if row is None:
                    skipped += 1
                    continue
                rows.append(row)

        payload = {
            "ok": not errors,
            "mode": mode,
            "dry_run": not commit,
            "scanned": len(live),
            "changed": len(rows),
            "skipped": skipped,
            "missing": missing,
            "deleted_skipped": deleted,
            "rows": rows,
            "errors": errors,
        }
        if options["json"]:
            self.stdout.write(json.dumps(payload, ensure_ascii=False))
        else:
            self._print_apply(payload)
        return self._apply_exit_code(payload)

    @staticmethod
    def _preview_one(item, mode):
        before = item["DocContent"] or ""
        after, removed = dataclean.clean_text(before, mode)
        if after == before:
            return None
        score, _hits = dataclean.analyze_text(before)
        bump = _wants_ver_bump(before, after)
        return {
            "doc_id": item["id"],
            "score": int(score),
            "rules": _rules_text(removed),
            "removed": removed,
            "ver_before": item["ver"],
            "ver_after": item["ver"] + 1 if bump else item["ver"],
            "log_id": None,
            "changed_chars": len(before) - len(after),
        }

    def _commit_one(self, doc_id: int, mode: str, operator: str):
        with transaction.atomic():
            doc = Doc.objects.select_for_update().filter(pk=doc_id).first()
            if doc is None or doc.deleted_at is not None:
                return None
            # 不信任扫描时的旧评分：锁住行后按当前正文重算，避免 TOCTOU
            before = doc.DocContent or ""
            after, removed = dataclean.clean_text(before, mode)
            if after == before:
                return None

            score, _hits = dataclean.analyze_text(before)
            bump = _wants_ver_bump(before, after)
            ver_before = int(doc.ver or 1)
            ver_after = ver_before + 1 if bump else ver_before
            now = _now()

            updates = {"DocContent": after, "modtime": now}
            if bump:
                updates["ver"] = F("ver") + 1
            Doc.objects.filter(pk=doc_id).update(**updates)
            # DocPlain 由生成列/触发器自动重算，绝不手写

            if bump:
                note = "二次清洗（%s）：移除 %s" % (mode, _removed_note(removed))
                DocRevision.objects.create(
                    doc_id=doc_id,
                    ver=ver_after,
                    editor_id=None,
                    editor_name=REV_EDITOR_NAME,
                    edit_time=now,
                    diff_html=dataclean.rev_note(note),
                    content=after,
                )

            log = DocCleanLog.objects.create(
                doc_id=doc_id,
                action="apply",
                mode=mode,
                score=int(score),
                rules=_rules_text(removed)[:200],
                ver_before=ver_before,
                ver_after=ver_after,
                before_content=before,
                after_content=after,
                operator=operator,
                created_at=now,
            )
            return {
                "doc_id": doc_id,
                "score": int(score),
                "rules": _rules_text(removed),
                "removed": removed,
                "ver_before": ver_before,
                "ver_after": ver_after,
                "log_id": log.id,
                "changed_chars": len(before) - len(after),
            }

    def _print_apply(self, payload):
        head = "[预览] " if payload["dry_run"] else "[已写入] "
        self.stdout.write(
            "%s模式 %s：扫描 %d 篇，改动 %d 篇，跳过 %d 篇"
            % (head, payload["mode"], payload["scanned"],
               payload["changed"], payload["skipped"]))
        if payload["deleted_skipped"]:
            self.stdout.write("  回收站不纳入，跳过：%s"
                              % ",".join(str(i) for i in payload["deleted_skipped"]))
        if payload["missing"]:
            self.stdout.write("  未找到：%s" % ",".join(str(i) for i in payload["missing"]))
        for row in payload["rows"]:
            self.stdout.write(
                "  %-6s 分 %-3s ver %s→%s  %-28s %s"
                % (row["doc_id"], row["score"], row["ver_before"], row["ver_after"],
                   row["rules"], row["removed"]))
        for error in payload["errors"]:
            self.stderr.write("  失败 %s" % error)
        if not payload["dry_run"] and payload["rows"]:
            self.stdout.write("  回滚：docclean rollback --log <log_id> --commit")
        elif payload["dry_run"]:
            self.stdout.write("  确认后加 --commit 写入（--mode repair 启用 B 级）")

    @staticmethod
    def _apply_exit_code(payload) -> int:
        if payload["errors"]:
            return 1
        if not payload["rows"]:
            return 2
        return 0

    # -------------------------------------------------------------- rollback
    def _rollback(self, options):
        log_id = options["log_id"]
        commit = options["commit"]
        operator = _operator(options)
        log = DocCleanLog.objects.filter(pk=log_id).first()
        if log is None:
            raise CommandError("未找到清洗台账：%s" % log_id)
        if log.action != "apply":
            raise CommandError("只有 apply 台账可回滚（#%s 是 %s）" % (log_id, log.action))
        if log.rolled_back_at is not None:
            raise CommandError("台账 #%s 已于 %s 回滚，不能重复回滚"
                               % (log_id, log.rolled_back_at))

        if not commit:
            payload = {
                "ok": True, "dry_run": True, "log_id": log_id, "doc_id": log.doc_id,
                "ver_before": log.ver_after, "ver_after": log.ver_after,
                "restored": False, "new_log_id": None,
            }
            if options["json"]:
                self.stdout.write(json.dumps(payload, ensure_ascii=False))
            else:
                self.stdout.write(
                    "[预览] 将按台账 #%s 恢复稿件 %s：%d 字 → %d 字"
                    % (log_id, log.doc_id,
                       len(log.after_content or ""), len(log.before_content or "")))
                self.stdout.write("  确认后加 --commit 写入")
            return 0

        now = _now()
        with transaction.atomic():
            doc = Doc.objects.select_for_update().filter(pk=log.doc_id).first()
            if doc is None:
                raise CommandError("稿件 %s 不存在" % log.doc_id)
            current = doc.DocContent or ""
            if current != (log.after_content or ""):
                raise CommandError(
                    "稿件 %s 的正文在清洗后又发生了变化，拒绝回滚（避免覆盖人工修改）"
                    % log.doc_id)

            restore = log.before_content or ""
            bump = _wants_ver_bump(current, restore)
            ver_before = int(doc.ver or 1)
            ver_after = ver_before + 1 if bump else ver_before
            updates = {"DocContent": restore, "modtime": now}
            if bump:
                updates["ver"] = F("ver") + 1
            Doc.objects.filter(pk=log.doc_id).update(**updates)

            if bump:
                DocRevision.objects.create(
                    doc_id=log.doc_id,
                    ver=ver_after,
                    editor_id=None,
                    editor_name=REV_EDITOR_NAME,
                    edit_time=now,
                    diff_html=dataclean.rev_note("回滚二次清洗 #%s" % log_id),
                    content=restore,
                )

            new_log = DocCleanLog.objects.create(
                doc_id=log.doc_id,
                action="rollback",
                mode=log.mode,
                score=log.score,
                rules=log.rules[:200],
                ver_before=ver_before,
                ver_after=ver_after,
                before_content=current,
                after_content=restore,
                operator=operator,
                created_at=now,
            )
            DocCleanLog.objects.filter(pk=log.id).update(rolled_back_at=now)

        payload = {
            "ok": True,
            "dry_run": False,
            "log_id": log_id,
            "doc_id": log.doc_id,
            "ver_before": ver_before,
            "ver_after": ver_after,
            "restored": True,
            "new_log_id": new_log.id,
        }
        if options["json"]:
            self.stdout.write(json.dumps(payload, ensure_ascii=False))
        else:
            self.stdout.write(
                "已回滚台账 #%s（稿件 %s，ver %s→%s，新台账 #%s）"
                % (log_id, log.doc_id, ver_before, ver_after, new_log.id))
        return 0
