"""Django 原生能力盘点的报告结构断言（纯源码静态扫描，无数据库/环境依赖）。

由原 `tools/django_audit.py` 完整迁入；脚本已退役，统计逻辑归 pytest 统一收集。
报告用于框架复盘（哪些原生能力已用上、哪些仍在手写），断言只校验小节完整、
统计口径自洽、关键能力确有使用；不断言「必须为零」的整改项，避免报告漂移即红。
"""

from __future__ import annotations

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHECKS = {
    "原生 SQL（cursor/cur.execute）": r"\b(?:cursor|cur)\.execute\(",
    "ORM annotate/Subquery/OuterRef": r"\.annotate\(|Subquery\(|OuterRef\(",
    "ORM F()/Q()": r'\bF\("|\bQ\(',
    "ORM bulk_create/bulk_update": r"bulk_create|bulk_update",
    "select_related/prefetch_related": r"select_related|prefetch_related",
    "transaction.atomic": r"transaction\.atomic",
    "手写分页函数": r"def (?:page_slice|clamp_page|total_pages_of)\(",
    "Django Paginator": r"Paginator\(",
    "django.forms / ModelForm": r"from django import forms|ModelForm|forms\.Form",
    "CBV（views.generic）": r"django\.views\.generic",
    "contrib.auth（login/authenticate）": r"from django\.contrib\.auth|authenticate\(|login\(",
    "自研认证（signed cookie + uid）": r"SESSION_COOKIE_NAME|session\[.uid.\]",
    "permission_required/user_passes_test": r"permission_required|user_passes_test",
    "自研守卫 role_required/perm_required": r"@role_required|@perm_required",
    "django.core.cache": r"from django\.core\.cache|cache\.get\(|cache\.set\(",
    "自研 TTL 缓存": r"_CACHE\[|CACHE_TTL",
    "get_object_or_404": r"get_object_or_404",
    "reverse()": r"\breverse\(",
    '硬编码 redirect("/…")': r'redirect\("/|redirect\(f"/',
    "logging": r"^import logging|logging\.getLogger",
    "print( 调试残留": r"(?m)^\s*print\(",
    "handler404/500": r"handler404|handler500",
    "WhiteNoise": r"whitenoise",
}

# 这些能力在当前代码里确实在用；全为 0 说明扫描失效或能力被移除，应人工复核。
MUST_BE_USED = (
    "原生 SQL（cursor/cur.execute）",
    "ORM annotate/Subquery/OuterRef",
    "ORM F()/Q()",
    "transaction.atomic",
    "Django Paginator",
    "django.forms / ModelForm",
    "自研认证（signed cookie + uid）",
    "自研守卫 role_required/perm_required",
    "django.core.cache",
    "reverse()",
    "logging",
    "handler404/500",
)

SQL_RE = re.compile(r"\b(?:cursor|cur)\.execute\(")
MODEL_CLASS_RE = re.compile(r"(?m)^class \w+\(models\.Model\)")
VALIDATION_RE = re.compile(
    r"(?m)^def (?:password_error|username_error|parse_date|to_int|parse_ids)")


def _source_texts() -> dict[str, str]:
    files: list[str] = []
    for directory in ("core", "oa"):
        base = os.path.join(ROOT, directory)
        for root, dirs, names in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for name in sorted(names):
                if name.endswith(".py"):
                    full = os.path.join(root, name)
                    files.append(os.path.relpath(full, ROOT).replace(os.sep, "/"))
    files.append("manage.py")
    return {path: _read(os.path.join(ROOT, path)) for path in sorted(files)}


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _counts() -> dict[str, int]:
    texts = _source_texts()
    result: dict[str, int] = {}
    for label, pattern in CHECKS.items():
        rx = re.compile(pattern, re.M)
        result[label] = sum(len(rx.findall(text)) for text in texts.values())
    return result


def _sql_per_file() -> dict[str, int]:
    return {path: len(SQL_RE.findall(text))
            for path, text in sorted(_source_texts().items()) if SQL_RE.search(text)}


def _report() -> str:
    """按原脚本的输出格式生成报告（供断言小节与统计行）。"""
    texts = _source_texts()

    lines = ["=== Django 原生接口使用情况 ==="]
    for label, pattern in CHECKS.items():
        per_file = {}
        total = 0
        rx = re.compile(pattern, re.M)
        for path, text in texts.items():
            n = len(rx.findall(text))
            if n:
                per_file[path] = n
                total += n
        top = ", ".join("%s×%d" % (os.path.basename(k), v)
                        for k, v in sorted(per_file.items(), key=lambda kv: -kv[1])[:4])
        lines.append("  %-34s %4d   %s" % (label, total, top))

    lines += ["", "=== 原生 SQL 分布（按文件）==="]
    for path, n in _sql_per_file().items():
        lines.append("  %-34s %3d" % (path, n))

    models = texts.get("core/models.py", "")
    lines += ["", "=== 模型 Meta 使用 ==="]
    for key in ("managed = False", "db_table", "indexes", "constraints", "unique_together"):
        lines.append("  %-18s %d" % (key, models.count(key)))
    lines.append("  模型类数: %d" % len(MODEL_CLASS_RE.findall(models)))

    val = texts.get("core/common.py", "")
    lines += ["", "=== 手写校验函数 ===",
              "  common.py 校验/解析函数: %d" % len(VALIDATION_RE.findall(val))]
    return "\n".join(lines)


@pytest.mark.unit
def test_report_sections_and_labels_complete():
    """四个小节与全部统计项都必须出现在报告里。"""
    out = _report()
    for title in ("=== Django 原生接口使用情况 ===",
                  "=== 原生 SQL 分布（按文件）===",
                  "=== 模型 Meta 使用 ===",
                  "=== 手写校验函数 ==="):
        assert title in out, "报告缺少小节：%s" % title
    for label in CHECKS:
        assert label in out, "报告缺少统计项：%s" % label
    assert "模型类数:" in out and "common.py 校验/解析函数:" in out


@pytest.mark.unit
def test_native_capability_counts_are_sane():
    """统计非负、关键原生能力确有使用、SQL 总量与按文件分布一致。"""
    counts = _counts()
    for label, n in counts.items():
        assert isinstance(n, int) and n >= 0, "%s 计数异常：%r" % (label, n)
        assert n <= 1000, "%s 计数超出合理范围：%d" % (label, n)
    for label in MUST_BE_USED:
        assert counts[label] > 0, "%s 应为已使用，实际为 0" % label

    per_file = _sql_per_file()
    assert per_file, "没有扫到任何原生 SQL 文件"
    assert sum(per_file.values()) == counts["原生 SQL（cursor/cur.execute）"], \
        "原生 SQL 按文件分布与总量不一致"
    assert all(n > 0 for n in per_file.values())

    out = _report()
    for path, n in per_file.items():
        assert "  %-34s %3d" % (path, n) in out, "SQL 分布行缺失：%s ×%d" % (path, n)


@pytest.mark.unit
def test_model_and_validation_stats_match_source():
    """模型 Meta / 模型类数 / 手写校验函数数与源码实际一致，且非空。"""
    models = _read(os.path.join(ROOT, "core", "models.py"))
    val = _read(os.path.join(ROOT, "core", "common.py"))
    out = _report()

    classes = len(MODEL_CLASS_RE.findall(models))
    assert classes > 0, "没有扫到任何模型类，检查器可能失效"
    assert "  模型类数: %d" % classes in out

    for key in ("managed = False", "db_table", "indexes", "constraints", "unique_together"):
        assert "  %-18s %d" % (key, models.count(key)) in out
    assert models.count("db_table") > 0, "模型未使用 db_table（检查口径可疑）"

    functions = len(VALIDATION_RE.findall(val))
    assert functions > 0, "没有扫到任何手写校验/解析函数，检查器可能失效"
    assert "  common.py 校验/解析函数: %d" % functions in out
