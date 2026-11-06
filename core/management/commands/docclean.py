#!/usr/bin/env python3
"""稿件二次清洗命令（当前只有只读扫描）。

用法：
    manage.py docclean scan                       # 全部未删除稿件，阈值 10
    manage.py docclean scan --json --min-score 0  # 机器可读，含全部稿件
    manage.py docclean scan --csv /tmp/clean.csv --limit 1000
    manage.py docclean scan --ids 1,2,3 --json

扫描只读取 `DocContent` / `DocPlain`，不写任何数据；清理动作（apply）待复核流程
确定后再实现。
"""

from __future__ import annotations

import csv
import json

from django.core.management.base import BaseCommand
from django.db.models import Q

from core import dataclean
from core.models import Doc

FIELDS = ("id", "DocTitle", "DocContent", "DocPlain", "Reporter", "gjdata", "status")


class Command(BaseCommand):
    help = "二次清洗：扫描可疑乱码/控制字符（只读，不改数据）"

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

    def handle(self, *args, **options):
        if options["action"] != "scan":
            return None
        return self._scan(options)

    # ------------------------------------------------------------------ scan
    def _scan(self, options):
        qs = Doc.objects.all()
        ids = [int(part) for part in options["ids"].split(",") if part.strip()]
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
