"""模型声明与物理库结构对账（原生化 P1 基线，只读）。

历史快照库（如 `oa_pg`）经历过 `SeparateDatabaseAndState` 的“只登记状态、
不改既有表”，会出现模型声明与物理表不一致而 `makemigrations --check`
仍显示干净的情况。这里直接对比 Django 模型元数据与数据库内省结果，
让结构漂移可被 `manage.py schema_audit` 和集成测试捕获。

比较范围：
- 表是否存在、模型声明列与物理列的差集（多余列/缺失列）；
- 普通列可空性、声明 collation 与 `db_default`；
- 主键列（含复合主键）；
- `Meta.indexes` 的名称、列顺序与唯一性；
- `Meta.constraints` / 字段级唯一约束的类型、列与 CHECK 约束引用列；
- `ForeignKey` 实际指向的表/列；
- `GeneratedField` 是否确实是数据库生成列、表达式非空且引用模型声明的源列。
"""

from __future__ import annotations

import re
from decimal import Decimal

from django.apps import apps
from django.db import connection, models

_PG_CAST_RE = re.compile(
    r"::[a-zA-Z_][a-zA-Z0-9_]*(?:\s+[a-zA-Z_][a-zA-Z0-9_]*)*"
    r"(?:\(\d+(?:,\d+)?\))?$"
)


def _column_info(cur, table: str) -> dict[str, dict]:
    """按列收集可空性、默认值、collation 与生成列元数据。"""
    vendor = connection.vendor
    if vendor == "postgresql":
        cur.execute(
            "SELECT column_name, is_nullable, column_default, collation_name, "
            "is_generated, generation_expression "
            "FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s",
            [table],
        )
        return {
            str(row[0]): {
                "nullable": str(row[1] or "").upper() == "YES",
                "default": row[2],
                "collation": str(row[3] or ""),
                "generated_state": str(row[4] or "").upper(),
                "generation_expression": str(row[5] or ""),
            }
            for row in cur.fetchall()
        }
    if vendor == "mysql":
        cur.execute(
            "SELECT COLUMN_NAME, IS_NULLABLE, COLUMN_DEFAULT, COLLATION_NAME, "
            "EXTRA, GENERATION_EXPRESSION "
            "FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [table],
        )
        result = {}
        for row in cur.fetchall():
            extra = str(row[4] or "").upper()
            state = "STORED" if "STORED" in extra else (
                "VIRTUAL" if "VIRTUAL" in extra else "")
            result[str(row[0])] = {
                "nullable": str(row[1] or "").upper() == "YES",
                "default": row[2],
                "collation": str(row[3] or ""),
                "generated_state": state,
                "generation_expression": str(row[5] or ""),
            }
        return result
    return {}


def _normalize_default(value) -> str:
    """把模型 db_default 与数据库默认值渲染成可比较的文本。"""
    if value is None:
        return ""
    text = str(value).strip()
    text = _PG_CAST_RE.sub("", text).strip()
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        text = text[1:-1].replace("''", "'")
    lowered = text.lower()
    if lowered in ("true", "t"):
        return "true"
    if lowered in ("false", "f"):
        return "false"
    return text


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


def _condition_columns(condition, model) -> tuple[str, ...] | None:
    """从 CheckConstraint 的 Q 条件中提取引用的物理列名。"""
    if not isinstance(condition, models.Q):
        return None
    found: list[str] = []

    def walk(node):
        for child in getattr(node, "children", ()):
            if isinstance(child, models.Q):
                walk(child)
            elif isinstance(child, tuple) and len(child) == 2:
                lookup = child[0]
                if not isinstance(lookup, str):
                    continue
                name = lookup.split("__", 1)[0]
                try:
                    column = model._meta.get_field(name).column or name
                except Exception:  # noqa: BLE001
                    column = name
                if column not in found:
                    found.append(column)

    walk(condition)
    return tuple(found)


def _field_columns(model, names) -> tuple[str, ...]:
    columns = []
    for field_name in names or ():
        name = str(field_name).lstrip("-")
        field = model._meta.get_field(name)
        columns.append(field.column or name)
    return tuple(columns)


def _index_columns(model, index) -> tuple[str, ...]:
    return _field_columns(model, index.fields)


def _pk_columns(meta) -> tuple[str, ...]:
    pk = meta.pk
    if isinstance(pk, models.CompositePrimaryKey):
        return tuple(field.column or field.name for field in pk.fields)
    return (pk.column or pk.name,)


def _check_columns(table: str, model, meta, actual_cols: set[str],
                   column_info: dict[str, dict], issues: list[dict]) -> None:
    """普通列可空性、collation、db_default 与生成列对账。"""
    generated_fields = [
        field for field in meta.local_fields
        if isinstance(field, models.GeneratedField)
    ]
    for field in meta.local_fields:
        column = field.column or field.name
        if column not in actual_cols:
            continue
        info = column_info.get(column)
        if info is None:
            continue

        if not isinstance(field, models.GeneratedField):
            if field.null != info["nullable"]:
                issues.append({
                    "table": table,
                    "kind": "nullability_mismatch",
                    "detail": "%s：模型 null=%s，库 nullable=%s"
                              % (column, field.null, info["nullable"]),
                })
            declared_collation = getattr(field, "db_collation", None)
            if declared_collation and declared_collation != info["collation"]:
                issues.append({
                    "table": table,
                    "kind": "collation_mismatch",
                    "detail": "%s：期望 %s，实际 %s"
                              % (column, declared_collation,
                                 info["collation"] or "默认"),
                })
            db_default = getattr(field, "db_default", models.NOT_PROVIDED)
            if (db_default is not models.NOT_PROVIDED
                    and isinstance(db_default, (str, int, float, Decimal))):
                actual_default = _normalize_default(info["default"])
                expected_default = _normalize_default(db_default)
                if actual_default != expected_default:
                    issues.append({
                        "table": table,
                        "kind": "default_mismatch",
                        "detail": "%s：期望默认值 %s，实际 %s"
                                  % (column, expected_default,
                                     actual_default or "无"),
                    })

    if not generated_fields:
        return
    for field in generated_fields:
        column = field.column
        if column not in actual_cols:
            continue
        info = column_info.get(column)
        if info is None:
            issues.append({
                "table": table,
                "kind": "generated_mismatch",
                "detail": "%s：无法读取生成列元数据" % column,
            })
            continue
        state = info["generated_state"]
        expression = info["generation_expression"]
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

            column_info = _column_info(cur, table)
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

            _check_columns(table, model, meta, actual_cols, column_info, issues)

            constraints = connection.introspection.get_constraints(cur, table)
            actual_pk = next(
                (tuple(info.get("columns") or ())
                 for info in constraints.values() if info.get("primary_key")),
                None,
            )
            expected_pk = _pk_columns(meta)
            if actual_pk != expected_pk:
                issues.append({
                    "table": table,
                    "kind": "pk_mismatch",
                    "detail": "期望 %s，实际 %s" % (expected_pk, actual_pk),
                })

            for index in meta.indexes:
                expected = _index_columns(model, index)
                info = constraints.get(index.name)
                actual = tuple(info.get("columns") or ()) if info else None
                expected_unique = bool(getattr(index, "unique", False))
                actual_unique = bool(info.get("unique")) if info else False
                if actual != expected or actual_unique != expected_unique:
                    issues.append({
                        "table": table,
                        "kind": "index_mismatch",
                        "detail": "%s：期望列 %s（unique=%s），实际 %s（unique=%s）"
                                  % (index.name, expected, expected_unique,
                                     actual, actual_unique),
                    })

            for constraint in meta.constraints:
                name = getattr(constraint, "name", "")
                if not name:
                    continue
                info = constraints.get(name)
                if info is None:
                    issues.append({
                        "table": table,
                        "kind": "constraint_missing",
                        "detail": name,
                    })
                    continue
                if isinstance(constraint, models.UniqueConstraint):
                    expected = _field_columns(model, constraint.fields)
                    actual = tuple(info.get("columns") or ())
                    if expected and not info.get("unique"):
                        issues.append({
                            "table": table,
                            "kind": "constraint_mismatch",
                            "detail": "%s：期望唯一约束，实际非唯一" % name,
                        })
                    elif expected and actual != expected:
                        issues.append({
                            "table": table,
                            "kind": "constraint_mismatch",
                            "detail": "%s：期望列 %s，实际 %s"
                                      % (name, expected, actual),
                        })
                elif isinstance(constraint, models.CheckConstraint):
                    if not info.get("check"):
                        issues.append({
                            "table": table,
                            "kind": "constraint_mismatch",
                            "detail": "%s：期望 CHECK 约束，实际非 CHECK" % name,
                        })
                    else:
                        expected = _condition_columns(
                            getattr(constraint, "condition", None), model)
                        actual = tuple(info.get("columns") or ())
                        if expected and set(actual) != set(expected):
                            issues.append({
                                "table": table,
                                "kind": "constraint_mismatch",
                                "detail": "%s：期望约束列 %s，实际 %s"
                                          % (name, expected, actual),
                            })

            unique_sets = {
                tuple(info.get("columns") or ())
                for info in constraints.values() if info.get("unique")
            }
            for field in meta.local_fields:
                if not field.unique or field.primary_key:
                    continue
                expected = (field.column or field.name,)
                if expected not in unique_sets:
                    issues.append({
                        "table": table,
                        "kind": "constraint_mismatch",
                        "detail": "%s：缺少唯一约束/唯一索引" % expected[0],
                    })
            for fields_tuple in meta.unique_together or ():
                expected = _field_columns(model, fields_tuple)
                if expected not in unique_sets:
                    issues.append({
                        "table": table,
                        "kind": "constraint_mismatch",
                        "detail": "unique_together %s：缺少唯一约束" % (expected,),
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
