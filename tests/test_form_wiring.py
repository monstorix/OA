"""表单接线门禁：视图读取的 POST 字段 ↔ 模板提交的字段，以及 JS 静态选择器可达性。

由原 `tools/audit_wiring.py` 完整迁入；脚本已退役，扫描与报告逻辑归 pytest 统一收集。

判定沿用原脚本的口径：
  * 报告分四段（视图读取键 / 模板提交字段 / 视图读但模板未交 / 模板交但视图未读）；
    第三段是「疑似断线」，历史上批量挂接标签失效就是这样暴露的，需人工核对；
  * JS 里的静态选择器（跳过含 `${` / `+` 的动态拼接）按选择器内的每个 token
    分别核对模板 id/class、JS 自建 id/class 与 `json_script` 运行时 id；
    第三方库前缀（w-e- / bi- / dmp- / bootstrap）跳过。
"""

from __future__ import annotations

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES = os.path.join(ROOT, "templates")
CORE = os.path.join(ROOT, "core")
STATIC = os.path.join(ROOT, "static")

VIEW_CALL_RE = re.compile(r'def (\w+)\(request[^)]*\):(.*?)(?=\ndef |\Z)', re.S)
POST_GET_RE = re.compile(r'request\.POST\.(?:get|getlist)\(\s*["\']([^"\']+)["\']')
FIELD_RE = re.compile(r'<(?:input|select|textarea)[^>]*\bname="([^"{]+)"')
DOM_ID_RE = re.compile(r'\bid="([^"{]+)"')
DOM_CLASS_RE = re.compile(r'class="([^"]*)"')
JS_GETID_RE = re.compile(r'getElementById\(\s*[\'"]([^\'"]+)[\'"]\s*\)')
JS_SEL_RE = re.compile(r'querySelector(?:All)?\(\s*[\'"]([^\'"]*)[\'"]\s*\)')

VENDOR_PREFIXES = ("w-e-", "bi-", "dmp-", "bootstrap")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _scan_views() -> dict[str, dict[str, set[str]]]:
    result: dict[str, dict[str, set[str]]] = {}
    for name in sorted(os.listdir(CORE)):
        if not name.endswith(".py"):
            continue
        source = _read(os.path.join(CORE, name))
        for match in VIEW_CALL_RE.finditer(source):
            keys = set(POST_GET_RE.findall(match.group(2)))
            if keys:
                result.setdefault(name, {})[match.group(1)] = keys
    return result


def _scan_templates() -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for base, _dirs, files in os.walk(TEMPLATES):
        for name in files:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            fields = set(FIELD_RE.findall(_read(path)))
            if fields:
                result[os.path.relpath(path, TEMPLATES)] = fields
    return result


def _scan_templates_dom() -> tuple[set[str], set[str]]:
    """模板里出现过的 id 与 class 词元（含 {% if %} 里的分支类名）。"""
    ids: set[str] = set()
    classes: set[str] = set()
    for base, _dirs, files in os.walk(TEMPLATES):
        for name in files:
            if not name.endswith(".html"):
                continue
            source = _read(os.path.join(base, name))
            ids |= set(DOM_ID_RE.findall(source))
            for attr in DOM_CLASS_RE.findall(source):
                classes |= {tok for tok in re.findall(r"[a-zA-Z][\w-]*", attr)}
    return ids, classes


def _scan_js_selectors() -> dict[str, set[str]]:
    """从 static/*.js 抽出静态选择器；动态拼接（含 ${ 或 +）一律跳过。"""
    found: dict[str, set[str]] = {}
    for name in sorted(os.listdir(STATIC)):
        if not name.endswith(".js"):
            continue
        source = _read(os.path.join(STATIC, name))
        raw = set("#" + x for x in JS_GETID_RE.findall(source)) | set(JS_SEL_RE.findall(source))
        static = {sel for sel in raw if sel and "${" not in sel and "+" not in sel}
        if static:
            found[name] = static
    return found


def _js_sources():
    for name in sorted(os.listdir(STATIC)):
        if name.endswith(".js"):
            yield name, _read(os.path.join(STATIC, name))


def _scan_js_made() -> tuple[set[str], set[str]]:
    """JS 自己创建并注入的 id / class（含 `el.id = 'x'` 与 innerHTML 里的 id="x"）。"""
    ids: set[str] = set()
    classes: set[str] = set()
    for _name, source in _js_sources():
        ids |= set(re.findall(r"""\bid\s*=\s*['"]([\w-]+)['"]""", source))
        ids |= set(re.findall(r"""\bid=["']([\w-]+)["']""", source))
        for chunk in re.findall(r"""className\s*=\s*['"]([^'"]+)['"]""", source):
            classes |= {tok for tok in chunk.split() if tok}
    return ids, classes


def _scan_json_script_ids() -> set[str]:
    """Django `json_script:"x"` 会在运行时渲染成 <script id="x">。"""
    found: set[str] = set()
    for base, _dirs, files in os.walk(TEMPLATES):
        for name in files:
            if name.endswith(".html"):
                source = _read(os.path.join(base, name))
                found |= set(re.findall(r'json_script:\s*["\']([^"\']+)["\']', source))
    return found


def _js_dom_misses() -> list[str]:
    """JS 静态选择器里，每个 token 都无法在模板 / JS 注入 / json_script 中落地的清单。

    按 token 而非整条选择器判定，避免把 `#repListBox .rep-row` 这类复合选择器
    整体当成一个名字而误报；JS 源码里出现两次及以上（选择器 + 创建）视为自建。
    """
    tpl_ids, tpl_classes = _scan_templates_dom()
    js_ids, js_classes = _scan_js_made()
    known_ids = tpl_ids | js_ids | _scan_json_script_ids()
    known_classes = tpl_classes | js_classes
    selectors = _scan_js_selectors()

    misses_out: list[str] = []
    for js_file, source in _js_sources():
        misses: set[str] = set()
        for sel in selectors.get(js_file, ()):
            for kind, token in re.findall(r"([#.])([A-Za-z_][\w-]*)", sel):
                if token.startswith(VENDOR_PREFIXES):
                    continue
                if source.count(token) >= 2:  # 选择器 + 创建/赋值，视为自建
                    continue
                pool = known_ids if kind == "#" else known_classes
                if token not in pool:
                    misses.add(kind + token)
        if misses:
            misses_out.append("%-22s %s" % (js_file, " ".join(sorted(misses))))
    return misses_out


def _report() -> str:
    """按原脚本的输出格式生成报告（供断言标题与对照行）。"""
    views = _scan_views()
    templates = _scan_templates()
    all_fields: set[str] = set().union(*templates.values()) if templates else set()

    lines = ["=== 视图读取的 POST 键 ==="]
    for module, mapping in views.items():
        for view, keys in mapping.items():
            lines.append("  %-18s %-26s %s" % (module, view, " ".join(sorted(keys))))

    lines += ["", "=== 模板提交的字段 ==="]
    for template, fields in sorted(templates.items()):
        lines.append("  %-34s %s" % (template, " ".join(sorted(fields))))

    lines += ["", "=== 视图读取、但任何模板都未提交（疑似断线）==="]
    broken = 0
    for module, mapping in views.items():
        for view, keys in mapping.items():
            missing = sorted(keys - all_fields)
            if missing:
                broken += 1
                lines.append("  %-18s %-26s %s" % (module, view, " ".join(missing)))
    if not broken:
        lines.append("  无")

    read_keys: set[str] = set()
    for mapping in views.values():
        for keys in mapping.values():
            read_keys |= keys
    spare = sorted(all_fields - read_keys)
    lines += ["", "=== 模板提交、但无视图读取（多为 JS 读取/拼装，仅供参考）===",
              "  " + (" ".join(spare) if spare else "无")]

    lines += ["", "=== JS 引用的 DOM 选择器，模板与 JS 中都找不到（疑似断线）==="]
    misses = _js_dom_misses()
    lines += ["  " + m for m in misses] if misses else ["  无"]
    return "\n".join(lines)


@pytest.mark.unit
def test_report_has_both_sections():
    """接线报告是人工复核项，不设「零断线」硬门槛；只校验两段输出完整。"""
    out = _report()
    assert "=== 模板提交的字段 ===" in out
    assert "=== 视图读取、但任何模板都未提交（疑似断线）===" in out


@pytest.mark.unit
def test_js_selectors_all_reachable():
    """JS 里的静态选择器必须能在模板 / JS 注入里落地。"""
    misses = _js_dom_misses()
    assert not misses, "JS 静态选择器断线 %d 处：\n%s" % (len(misses), "\n".join(misses))


@pytest.mark.unit
def test_template_fields_vs_view_reads():
    """模板提交字段与视图读取字段的对照必须逐条落到报告里（第三段 = 疑似断线）。"""
    views = _scan_views()
    templates = _scan_templates()
    assert views, "没有扫到任何视图 POST 读取，检查器可能失效"
    assert templates, "没有扫到任何模板字段，检查器可能失效"

    all_fields: set[str] = set().union(*templates.values())
    read_keys: set[str] = set()
    for mapping in views.values():
        for keys in mapping.values():
            read_keys |= keys
    # 两边都非空且有交集，说明字段提取有效（否则对照会退化成「全断线」）
    assert read_keys, "没有扫到任何视图读取键"
    assert all_fields & read_keys, "模板字段与视图读取键完全无交集，检查器可能失效"

    out = _report()
    broken = 0
    for module, mapping in views.items():
        for view, keys in mapping.items():
            missing = sorted(keys - all_fields)
            if not missing:
                continue
            broken += 1
            assert "  %-18s %-26s %s" % (module, view, " ".join(missing)) in out, \
                "断线对照行未进入报告：%s %s" % (module, view)

    if broken:
        assert "=== 视图读取、但任何模板都未提交（疑似断线）===\n  无" not in out, \
            "有断线却报告为「无」"
    else:
        assert "=== 视图读取、但任何模板都未提交（疑似断线）===\n  无" in out, \
            "零断线时报告未输出「无」"

    spare = all_fields - read_keys
    assert "  " + (" ".join(sorted(spare)) if spare else "无") in out, \
        "模板提交但视图未读取的自由字段未进入报告"
