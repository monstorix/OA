"""模型声明与物理库结构对账（原生化 P1 基线，只读）。

历史快照库（如 `oa_pg`）经历过 `SeparateDatabaseAndState` 的“只登记状态、
不改既有表”，会出现模型声明与物理表不一致而 `makemigrations --check`
仍显示干净的情况。这里直接对比 Django 模型元数据与数据库内省结果，
让结构漂移可被 `manage.py schema_audit` 和集成测试捕获。

比较范围：
- 表是否存在、模型声明列与物理列的差集（多余列/缺失列）；
- `Meta.indexes` 的索引名与列顺序；
- `Meta.constraints` 的约束名；
- `ForeignKey` 实际指向的表/列。

不判断 `DocPlain` / `DocTitlePlain` 的具体生成方式（普通列 + 触发器或
数据库生成列均可）。
"""

from __future__ import annotations

from django.apps import apps
from django.db import connection, models


def _index_columns(model, index) -> tuple[str, ...]:
    columns = []
    for field_name in index.fields:
        name = field_name.lstrip("-")
        field = model._meta.get_field(name)
        columns.append(field.column or name)
    return tuple(columns)


def audit_schema() -> dict:
    """返回 {'ok': bool, 'tables_checked': int, 'issues': [...]}。"""
    issues: list[dict] = []
    checked = 0
    with connection.cursor() as cur:
        existing_tables = set(connection.introspection.table_names(cur))
        for model in apps.get_app_config("core").get_models():
            meta = model._meta
            table = meta.db_table
            checked += 1
            if table not in existing_tables:
                issues.append({"table": table, "kind": "table_missing", "detail": "表不存在"})
                continue

            actual_cols = {
                field.name
                for field in connection.introspection.get_table_description(cur, table)
            }
            model_cols = {
                field.column for field in meta.local_fields if field.column
            }
            for column in sorted(actual_cols - model_cols):
                issues.append({"table": table, "kind": "column_extra", "detail": column})
            for column in sorted(model_cols - actual_cols):
                issues.append({"table": table, "kind": "column_missing", "detail": column})

            constraints = connection.introspection.get_constraints(cur, table)

            for index in meta.indexes:
                expected = _index_columns(model, index)
                info = constraints.get(index.name)
                actual = tuple(info.get("columns") or ()) if info else None
                if actual != expected:
                    issues.append({
                        "table": table,
                        "kind": "index_mismatch",
                        "detail": "%s：期望 %s，实际 %s" % (index.name, expected, actual),
                    })

            for constraint in meta.constraints:
                name = getattr(constraint, "name", "")
                if name and name not in constraints:
                    issues.append({
                        "table": table,
                        "kind": "constraint_missing",
                        "detail": name,
                    })

            foreign_targets: dict[str, tuple[str, str]] = {}
            for info in constraints.values():
                target = info.get("foreign_key")
                columns = tuple(info.get("columns") or ())
                if target and len(columns) == 1:
                    foreign_targets[columns[0]] = tuple(target)

            for field in meta.local_fields:
                if not isinstance(field, models.ForeignKey):
                    continue
                target_field = field.target_field
                expected = (
                    target_field.model._meta.db_table,
                    target_field.column,
                )
                actual = foreign_targets.get(field.column)
                if actual is None:
                    issues.append({
                        "table": table,
                        "kind": "fk_missing",
                        "detail": "%s -> %s.%s" % (field.column, expected[0], expected[1]),
                    })
                elif actual != expected:
                    issues.append({
                        "table": table,
                        "kind": "fk_mismatch",
                        "detail": "%s：期望 %s，实际 %s" % (field.column, expected, actual),
                    })

    return {"ok": not issues, "tables_checked": checked, "issues": issues}
