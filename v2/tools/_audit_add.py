# -*- coding: utf-8 -*-
"""给 audit_wiring.py 增加「JS 选择器 ↔ 模板 DOM」检查（一次性脚本）。"""
import io

P = 'tools/audit_wiring.py'
s = io.open(P, encoding='utf-8').read()
assert 'scan_js_dom' not in s

s = s.replace(
    "ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\nTPL_ROOT = os.path.join(ROOT, 'templates')\nCORE = os.path.join(ROOT, 'core')",
    "ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n"
    "TPL_ROOT = os.path.join(ROOT, 'templates')\n"
    "CORE = os.path.join(ROOT, 'core')\n"
    "STATIC = os.path.join(ROOT, 'static')", 1)

s = s.replace(
    "FIELD_RE = re.compile(r'<(?:input|select|textarea)[^>]*\\bname=\"([^\"{]+)\"')",
    "FIELD_RE = re.compile(r'<(?:input|select|textarea)[^>]*\\bname=\"([^\"{]+)\"')\n"
    "DOM_ID_RE = re.compile(r'\\bid=\"([^\"{]+)\"')\n"
    "DOM_CLASS_RE = re.compile(r'class=\"([^\"]*)\"')\n"
    "JS_GETID_RE = re.compile(r'getElementById\\(\\s*[\\'\"]([^\\'\"]+)[\\'\"]\\s*\\)')\n"
    "JS_SEL_RE = re.compile(r'querySelector(?:All)?\\(\\s*[\\'\"]([^\\'\"]*)[\\'\"]\\s*\\)')\n"
    "JS_MAKE_RE = re.compile(r'(?:className\\s*=\\s*|class=\\\\?[\"\\'])([\\w\\s-]+)')", 1)

ADD = '''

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
                classes |= {tok for tok in re.findall(r'[a-zA-Z][\\w-]*', attr)}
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


def scan_js_made() -> tuple[set[str], set[str]]:
    """JS 自己创建并注入的 id / class（模板里自然没有）。"""
    ids: set[str] = set()
    classes: set[str] = set()
    for name in sorted(os.listdir(STATIC)):
        if not name.endswith('.js'):
            continue
        source = open(os.path.join(STATIC, name), encoding='utf-8').read()
        ids |= set(DOM_ID_RE.findall(source))
        for chunk in JS_MAKE_RE.findall(source):
            classes |= {tok for tok in chunk.split() if tok}
    return ids, classes


def audit_js_dom() -> int:
    tpl_ids, tpl_classes = scan_templates_dom()
    js_ids, js_classes = scan_js_made()
    selectors = scan_js_selectors()
    known_ids = tpl_ids | js_ids
    known_classes = tpl_classes | js_classes

    print()
    print('=== JS 引用的 DOM 选择器，模板与 JS 中都找不到（疑似断线）===')
    broken = 0
    for js_file, sels in selectors.items():
        misses = []
        for sel in sorted(sels):
            if sel.startswith('#') and len(sel) > 1:
                if sel[1:] not in known_ids:
                    misses.append(sel)
            elif sel.startswith('.') and len(sel) > 1:
                if sel[1:] not in known_classes:
                    misses.append(sel)
        if misses:
            broken += len(misses)
            print('  %-22s %s' % (js_file, ' '.join(misses)))
    if not broken:
        print('  无')
    return broken

'''
s = s.replace("\ndef main() -> int:", ADD + "\ndef main() -> int:", 1)

s = s.replace("    print('  ' + (' '.join(spare) if spare else '无'))\n    return 0",
              "    print('  ' + (' '.join(spare) if spare else '无'))\n"
              "    audit_js_dom()\n"
              "    return 0", 1)
io.open(P, 'w', encoding='utf-8').write(s)
print('audit_wiring.py: 已增加 JS↔DOM 检查')
