"""原生化结构对账：模型声明 vs 物理库（只读）。

用法：
    python3 manage.py schema_audit
    python3 manage.py schema_audit --json

有差异时退出码为 1，可用于部署前/CI 门禁。
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from core.db_schema import audit_schema

LABELS = {
    "table_missing": "表缺失",
    "column_extra": "多余列",
    "column_missing": "缺失列",
    "nullability_mismatch": "可空性不符",
    "collation_mismatch": "排序规则不符",
    "default_mismatch": "默认值不符",
    "pk_mismatch": "主键不符",
    "index_mismatch": "索引不符",
    "constraint_missing": "约束缺失",
    "constraint_mismatch": "约束不符",
    "fk_missing": "外键缺失",
    "fk_mismatch": "外键不符",
    "generated_mismatch": "生成列不符",
}


class Command(BaseCommand):
    help = "模型声明与物理库结构对账（只读；有差异时退出 1）"

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="以 JSON 输出，供脚本消费")

    def handle(self, *args, **opts):
        result = audit_schema()
        if opts["json"]:
            self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
        elif result["ok"]:
            self.stdout.write(
                "结构对账通过：%d 张核心模型表与模型声明一致。" % result["tables_checked"]
            )
        else:
            self.stdout.write("发现 %d 处结构差异：" % len(result["issues"]))
            for issue in result["issues"]:
                label = LABELS.get(issue["kind"], issue["kind"])
                self.stdout.write(
                    "  [%s] %s：%s" % (label, issue["table"], issue["detail"])
                )
        if not result["ok"]:
            raise SystemExit(1)
