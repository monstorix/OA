"""模型声明与物理库结构对账（原生化 P1 基线，只读）。

历史快照库（如 `oa_pg`）经历过 `SeparateDatabaseAndState` 的“只登记状态、
不改既有表”，会出现模型声明与物理表不一致而 `makemigrations --check`
仍显示干净的情况。这里直接对比 Django 模型元数据与数据库内省结果，
让结构漂移可被 `manage.py schema_audit` 和集成测试捕获。

比较范围：
- 表是否存在、模型声明列与物理列的差集（多余列/缺失列）；
- `Meta.indexes` 的索引名与列顺序；
- `Meta.constraints` 的约束名；
- `ForeignKey` 实际指向的表/列；
- `GeneratedField` 是否确实是数据库生成列、表达式非空且引用模型声明的源列。
"""

from __future__ import annotations

from django.apps import apps
from django.db import connection, models


def _generated_columns(cur, table: str) -> dict[str, tuple[str, str]]:
    """返回 {列名: (生成方式, 生成表达式)}；PG 生成方式为 ALWAYS/NEVER。"""
    vendor = connection.vendor
    if vendor == "postgresql":
        cur.execute(
            "SELECT column_name, is_generated, generation_expression "
            "FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s",
            [table],
        )
        return {
            str(row[0]): (str(row[1] or "").upper(), str(row[2] or ""))
            for row in cur.fetchall()
        }
    if vendor == "mysql":
        cur.execute(
            "SELECT COLUMN_NAME, EXTRA, GENERATION_EXPRESSION "
            "FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [table],
        )
        result = {}
        for row in cur.fetchall():
            extra = str(row[1] or "").upper()
            state = "STORED" if "STORED" in extra else (
                "VIRTUAL" if "VIRTUAL" in extra else "")
            result[str(row[0])] = (state, str(row[2] or ""))
        return result
    return {}


def _expression_columns(expr, model) -> set[str]:
    """收集表达式引用到的模型物理列名（用于核对生成表达式）。"""
    columns: set[str] = set()
    if isinstance(expr, models.F):
        try:
            target = model._meta.get_field(expr.name)
            columns.add(target.column or expr.name)
        except Exception:  # noqa: BLE001 —— 表达式里可能引用了别名
            columns.add(expr.name)
    for child in getattr(expr, "get_source_expressions", list)():
        if child is not None:
            columns |= _expression_columns(child, model)
    return columns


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

            generated_fields = [
                field for field in meta.local_fields
                if isinstance(field, models.GeneratedField)
            ]
            if generated_fields:
                generated_meta = _generated_columns(cur, table)
                for field in generated_fields:
                    column = field.column
                    if column not in actual_cols:
                        continue
                    info = generated_meta.get(column)
                    if info is None:
                        issues.append({
                            "table": table,
                            "kind": "generated_mismatch",
                            "detail": "%s：无法读取生成列元数据" % column,
                        })
                        continue
                    state, expression = info
                    is_generated = (
                        state == "ALWAYS" if connection.vendor == "postgresql"
                        else state in ("STORED", "VIRTUAL")
                    )
                    if not is_generated:
                        issues.append({
                            "table": table,
                            "kind": "generated_mismatch",
                            "detail": "%s：期望数据库生成列，实际 %s"
                                      % (column, state or "普通列"),
                        })
                        continue
                    if not expression.strip():
                        issues.append({
                            "table": table,
                            "kind": "generated_mismatch",
                            "detail": "%s：生成表达式为空" % column,
                        })
                        continue
                    for source in sorted(_expression_columns(field.expression, model)):
                        if source.lower() not in expression.lower():
                            issues.append({
                                "table": table,
                                "kind": "generated_mismatch",
                                "detail": "%s：生成表达式未引用源列 %s"
                                          % (column, source),
                            })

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
