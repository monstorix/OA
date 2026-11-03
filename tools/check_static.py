#!/usr/bin/env python3
"""静态引用检查：模板里 `{% static 'x' %}` 与页面写死的 `/static/...` 是否真的存在。

为什么需要它：v2 曾经通过 STATICFILES_DIRS 借用旧站根目录的 css/js/vendor，
这些目录归入 `v1/` 之后如果还有引用，页面会在浏览器里 404——服务端渲染是 200，
`regress` 看不见，只有浏览器控制台会报错。本脚本把它们找出来。

用法：
    cd <仓库根> && python3 tools/check_static.py

退出码：0 全部存在；1 有缺失（部署前必须为 0）。
"""

from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")
TEMPLATES = os.path.join(ROOT, "templates")

STATIC_TAG = re.compile(r"{%\s*static\s+'([^']+)'\s*%}")
LITERAL = re.compile(r"""(?:src|href)=["']/static/([^"'?#]+)""")


def walk_templates():
    for base, _dirs, files in os.walk(TEMPLATES):
        for name in files:
            if name.endswith(".html"):
                yield os.path.join(base, name)


def main() -> int:
    missing: list[tuple[str, str, int]] = []
    checked = 0
    for path in walk_templates():
        rel_tpl = os.path.relpath(path, ROOT)
        with open(path, encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                for match in STATIC_TAG.finditer(line):
                    checked += 1
                    target = match.group(1)
                    full = os.path.join(STATIC, target)
                    if not os.path.exists(full):
                        missing.append((rel_tpl, target, lineno))
                for match in LITERAL.finditer(line):
                    checked += 1
                    target = match.group(1)
                    if "{%" in target or "+" in target:
                        continue
                    full = os.path.join(STATIC, target)
                    if not os.path.exists(full):
                        missing.append((rel_tpl, target, lineno))

    # JS 里也可能写死静态子路径（例如 vendor/...）——只查 /static/ 前缀
    for base, _dirs, files in os.walk(STATIC):
        for name in files:
            if not name.endswith(".js"):
                continue
            path = os.path.join(base, name)
            with open(path, encoding="utf-8", errors="ignore") as fh:
                for lineno, line in enumerate(fh, 1):
                    for match in re.finditer(r"['\"]/static/([^'\"?#]+)", line):
                        target = match.group(1)
                        checked += 1
                        if not os.path.exists(os.path.join(STATIC, target)):
                            missing.append((os.path.relpath(path, ROOT), target, lineno))

    for tpl, target, lineno in missing:
        print("✗ %s:%d  static/%s" % (tpl, lineno, target))
    print("\n检查引用 %d 处；缺失 %d 处" % (checked, len(missing)))
    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
