#!/usr/bin/env python3
"""表单接线审计：视图读取的 POST 字段 ↔ 模板提交的字段。

用途：迁移或改动页面后快速发现「视图在读、页面没交」的断线
（历史上批量挂接标签就是这样失效的：视图读 tagid，页面从不提交）。

用法：
    cd v2 && python3 tools/audit_wiring.py

输出三部分：
    1. 每个视图读取的 POST 键；
    2. 每个模板提交的字段；
    3. 视图读取但**任何模板都没有**的键（最强信号，通常即断线）；
       以及模板提交但没有任何视图读取的键（多为 JS 动态读取或拼装，仅供参考）。

注意：由 JS 在运行时注入的隐藏域（如编辑页的 tagid）不会出现在静态扫描里，
      需结合 `tools/` 之外的浏览器验收确认；第 3 部分的「断线」应先人工核对。
"""

from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TPL_ROOT = os.path.join(ROOT, 'templates')
CORE = os.path.join(ROOT, 'core')

VIEW_CALL_RE = re.compile(r'def (\w+)\(request[^)]*\):(.*?)(?=\ndef |\Z)', re.S)
POST_GET_RE = re.compile(r'request\.POST\.(?:get|getlist)\(\s*["\']([^"\']+)["\']')
FIELD_RE = re.compile(r'<(?:input|select|textarea)[^>]*\bname="([^"{]+)"')


def scan_views() -> dict[str, dict[str, set[str]]]:
    result: dict[str, dict[str, set[str]]] = {}
    for name in sorted(os.listdir(CORE)):
        if not name.endswith('.py'):
            continue
        source = open(os.path.join(CORE, name), encoding='utf-8').read()
        for match in VIEW_CALL_RE.finditer(source):
            keys = set(POST_GET_RE.findall(match.group(2)))
            if keys:
                result.setdefault(name, {})[match.group(1)] = keys
    return result


def scan_templates() -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for root, _dirs, files in os.walk(TPL_ROOT):
        for name in files:
            if not name.endswith('.html'):
                continue
            path = os.path.join(root, name)
            source = open(path, encoding='utf-8').read()
            fields = set(FIELD_RE.findall(source))
            if fields:
                result[os.path.relpath(path, TPL_ROOT)] = fields
    return result


def main() -> int:
    views = scan_views()
    templates = scan_templates()
    all_fields: set[str] = set().union(*templates.values()) if templates else set()

    print('=== 视图读取的 POST 键 ===')
    for module, mapping in views.items():
        for view, keys in mapping.items():
            print('  %-18s %-26s %s' % (module, view, ' '.join(sorted(keys))))

    print()
    print('=== 模板提交的字段 ===')
    for template, fields in sorted(templates.items()):
        print('  %-34s %s' % (template, ' '.join(sorted(fields))))

    print()
    print('=== 视图读取、但任何模板都未提交（疑似断线）===')
    broken = 0
    for module, mapping in views.items():
        for view, keys in mapping.items():
            missing = sorted(keys - all_fields)
            if missing:
                broken += 1
                print('  %-18s %-26s %s' % (module, view, ' '.join(missing)))
    if not broken:
        print('  无')

    print()
    print('=== 模板提交、但无视图读取（多为 JS 读取/拼装，仅供参考）===')
    read_keys: set[str] = set()
    for mapping in views.values():
        for keys in mapping.values():
            read_keys |= keys
    spare = sorted(all_fields - read_keys)
    print('  ' + (' '.join(spare) if spare else '无'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
