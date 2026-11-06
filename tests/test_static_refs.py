"""静态引用门禁：模板里 `{% static 'x' %}` 与页面写死的 `/static/...` 是否真的存在。

由原 `tools/check_static.py` 完整迁入；脚本已退役，逻辑归 pytest 统一收集。
"""

from __future__ import annotations

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")
TEMPLATES = os.path.join(ROOT, "templates")

STATIC_TAG = re.compile(r"{%\s*static\s+'([^']+)'\s*%}")
LITERAL = re.compile(r"""(?:src|href)=["']/static/([^"'?#]+)""")
JS_LITERAL = re.compile(r"""['"]/static/([^'"?\#]+)""")


def _walk_html():
    for base, _dirs, files in os.walk(TEMPLATES):
        for name in files:
            if name.endswith(".html"):
                yield os.path.join(base, name)


def _walk_js():
    for base, _dirs, files in os.walk(STATIC):
        for name in files:
            if name.endswith(".js"):
                yield os.path.join(base, name)


@pytest.mark.unit
def test_static_references_all_exist():
    missing: list[str] = []
    checked = 0
    for path in _walk_html():
        rel_tpl = os.path.relpath(path, ROOT)
        with open(path, encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                for match in STATIC_TAG.finditer(line):
                    checked += 1
                    target = match.group(1)
                    if not os.path.exists(os.path.join(STATIC, target)):
                        missing.append("%s:%d static/%s" % (rel_tpl, lineno, target))
                for match in LITERAL.finditer(line):
                    checked += 1
                    target = match.group(1)
                    if "{%" in target or "+" in target:
                        continue
                    if not os.path.exists(os.path.join(STATIC, target)):
                        missing.append("%s:%d static/%s" % (rel_tpl, lineno, target))
    for path in _walk_js():
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for lineno, line in enumerate(fh, 1):
                for match in JS_LITERAL.finditer(line):
                    checked += 1
                    target = match.group(1)
                    if not os.path.exists(os.path.join(STATIC, target)):
                        missing.append("%s:%d static/%s" % (
                            os.path.relpath(path, ROOT), lineno, target))
    assert checked, "没有扫到任何静态引用，检查器可能失效"
    assert not missing, "静态引用缺失 %d 处：\n%s" % (len(missing), "\n".join(missing))
