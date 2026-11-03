#!/usr/bin/env python3
"""表单接线审计：视图读取的 POST 字段 ↔ 模板提交的字段。

用途：迁移或改动页面后快速发现「视图在读、页面没交」的断线
（历史上批量挂接标签就是这样失效的：视图读 tagid，页面从不提交）。

用法：
    cd <仓库根> && python3 tools/audit_wiring.py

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
STATIC = os.path.join(ROOT, 'static')

VIEW_CALL_RE = re.compile(r'def (\w+)\(request[^)]*\):(.*?)(?=\ndef |\Z)', re.S)
POST_GET_RE = re.compile(r'request\.POST\.(?:get|getlist)\(\s*["\']([^"\']+)["\']')
FIELD_RE = re.compile(r'<(?:input|select|textarea)[^>]*\bname="([^"{]+)"')
DOM_ID_RE = re.compile(r'\bid="([^"{]+)"')
DOM_CLASS_RE = re.compile(r'class="([^"]*)"')
JS_GETID_RE = re.compile(r'getElementById\(\s*[\'"]([^\'"]+)[\'"]\s*\)')
JS_SEL_RE = re.compile(r'querySelector(?:All)?\(\s*[\'"]([^\'"]*)[\'"]\s*\)')
JS_MAKE_RE = re.compile(r'(?:className\s*=\s*|class=\\?["\'])([\w\s-]+)')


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



def scan_templates_dom() -> tuple[set[str], set[str]]:
    """模板里出现过的 id 与 class 词元（含 {% if %} 里的分支类名）。"""
    ids: set[str] = set()
    classes: set[str] = set()
    for root, _dirs, files in os.walk(TPL_ROOT):
        for name in files:
            if not name.endswith('.html'):
                continue
            source = open(os.path.join(root, name), encoding='utf-8').read()
            ids |= set(DOM_ID_RE.findall(source))
            for attr in DOM_CLASS_RE.findall(source):
                classes |= {tok for tok in re.findall(r'[a-zA-Z][\w-]*', attr)}
    return ids, classes


def scan_js_selectors() -> dict[str, set[str]]:
    """从 static/*.js 抽出静态选择器；动态拼接（含 ${ 或 +）一律跳过。"""
    found: dict[str, set[str]] = {}
    for name in sorted(os.listdir(STATIC)):
        if not name.endswith('.js'):
            continue
        source = open(os.path.join(STATIC, name), encoding='utf-8').read()
        raw = set('#' + x for x in JS_GETID_RE.findall(source)) | set(JS_SEL_RE.findall(source))
        static = {sel for sel in raw if sel and '${' not in sel and '+' not in sel}
        if static:
            found[name] = static
    return found


VENDOR_PREFIXES = ('w-e-', 'bi-', 'dmp-', 'bootstrap')


def _js_sources():
    for name in sorted(os.listdir(STATIC)):
        if name.endswith('.js'):
            yield name, open(os.path.join(STATIC, name), encoding='utf-8').read()


def scan_js_made() -> tuple[set[str], set[str]]:
    """JS 自己创建并注入的 id / class（含 `el.id = 'x'` 与 innerHTML 里的 id="x"）。"""
    ids: set[str] = set()
    classes: set[str] = set()
    for _name, source in _js_sources():
        ids |= set(re.findall(r"""\bid\s*=\s*['"]([\w-]+)['"]""", source))
        ids |= set(re.findall(r"""\bid=["']([\w-]+)["']""", source))
        for chunk in re.findall(r"""className\s*=\s*['"]([^'"]+)['"]""", source):
            classes |= {tok for tok in chunk.split() if tok}
    return ids, classes


def scan_json_script_ids() -> set[str]:
    """Django `json_script:"x"` 会在运行时渲染成 <script id="x">。"""
    found: set[str] = set()
    for root, _dirs, files in os.walk(TPL_ROOT):
        for name in files:
            if name.endswith('.html'):
                source = open(os.path.join(root, name), encoding='utf-8').read()
                found |= set(re.findall(r'json_script:\s*["\']([^"\']+)["\']', source))
    return found


def audit_js_dom() -> int:
    """JS 里的静态选择器是否都能在模板 / JS 注入 / 第三方库里落地。

    判定按**选择器里的每个 token**（#id 与 .class）分别做，避免把
    `#repListBox .rep-row` 这种复合选择器整体当成一个名字而误报。
    """
    tpl_ids, tpl_classes = scan_templates_dom()
    js_ids, js_classes = scan_js_made()
    known_ids = tpl_ids | js_ids | scan_json_script_ids()
    known_classes = tpl_classes | js_classes

    print()
    print('=== JS 引用的 DOM 选择器，模板与 JS 中都找不到（疑似断线）===')
    broken = 0
    for js_file, source in _js_sources():
        misses = set()
        for sel in scan_js_selectors().get(js_file, ()):
            for kind, token in re.findall(r'([#.])([A-Za-z_][\w-]*)', sel):
                if token.startswith(VENDOR_PREFIXES):
                    continue
                if source.count(token) >= 2:      # 选择器 + 创建/赋值，视为自建
                    continue
                pool = known_ids if kind == '#' else known_classes
                if token not in pool:
                    misses.add(kind + token)
        if misses:
            broken += len(misses)
            print('  %-22s %s' % (js_file, ' '.join(sorted(misses))))
    if not broken:
        print('  无')
    return broken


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
    audit_js_dom()
    return 0


if __name__ == '__main__':
    sys.exit(main())
