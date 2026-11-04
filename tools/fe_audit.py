#!/usr/bin/env python3
"""前端 BS6 合规门禁（静态扫描，无浏览器依赖）。

硬红线（发现即退出码 1）：
  A. 设计系统 07 禁用的 BS5 类名（btn-primary/form-check/col-md-* 等）出现在
     引 Bootstrap 的模板或 JS 里；BS4 间距类 mr-/ml-/pl-/pr-* 同样拦截
     （core/legacy.html 豁免——那是刻意不引框架的 IE 提示页，样式自包含）；
  B. Bulma 风格类（is-* / has-*）既不在 BS6 也不在项目 CSS 中，即旧框架残留。

报告项（不失败）：「未知类」清单——BS6 与项目 CSS（static/*.css + 模板内联
style）都找不到的 class token。多数是 JS 选择器锚点，供人工复核。

用法：python3 tools/fe_audit.py
"""
from __future__ import annotations

import glob
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
CLASS_RE = re.compile(r'class=["\']([^"\'\\]+)["\']')
DYN_RE = re.compile(
    r"""class(?:List\.(?:add|toggle|remove)|Name\s*=\s*|Name\s*\+=)\s*['"`]([^'"`]+)['"`]""")
BULMA_PAT = re.compile(r"^(is|has)-[a-z]", re.I)

# 设计系统 07 明确禁用的 BS5 类名前缀（另含 BS4 时代已移除的类）。
# 命中后还会再校验「BS6 与项目 CSS 里确实没有」才判失败，避免误伤仍保留的类。
BS5_BANNED = (
    # BS5 语义化按钮 / 表单
    "form-check", "form-select", "form-group", "btn-primary", "btn-secondary",
    "btn-success", "btn-danger", "btn-warning", "btn-info", "btn-light", "btn-dark",
    "btn-block", "custom-control", "custom-select", "custom-file", "custom-checkbox",
    "custom-switch", "input-group-append", "input-group-prepend",
    # BS5 语义色 / 排版
    "text-body-secondary", "bg-body-secondary", "text-bg-", "text-muted",
    "font-weight-", "float-left", "float-right", "text-left", "text-right",
    "sr-only", "badge-pill", "embed-responsive", "jumbotron", "no-gutters",
    # 网格（BS6 用冒号断点，如 lg:col-3）
    "col-sm-", "col-md-", "col-lg-", "col-xl-", "row-cols-",
)

# BS4 的 data-* 属性（BS5 起统一为 data-bs-*）
BS4_ATTR = ("data-toggle=", "data-target=", "data-dismiss=", "data-ride=", "data-parent=")
# BS4 间距类：与 BS6 的 me-/ms- 极易混淆，单独拦截
BS4_SPACING = re.compile(r"^(?:mr|ml|pl|pr)-\d")
# BS5 字号类 fs-1 … fs-6：BS6 改成了 fs-xs/sm/md/lg/xl/2xl…，
# 写 fs-2/fs-3 在 BS6 里完全无效（不报错，只是不生效）——幽灵类必须拦。
BS5_FONT = re.compile(r"^fs-[1-6]$")


def css_classes(text: str) -> set:
    out = set()
    for sel, _ in RULE_RE.findall(text):
        for m in re.finditer(r"\.((?:[A-Za-z0-9_-]|\\.)+)", sel):
            out.add(m.group(1).replace("\\", "").split(":")[0])
    return out


def main() -> int:
    bs6 = css_classes(io.open(
        "static/vendor/bootstrap6/bootstrap.min.css", encoding="utf-8", errors="replace").read())

    files = []
    for root, _, fs in os.walk("templates"):
        files += [os.path.join(root, f) for f in fs if f.endswith(".html")]
    files += sorted(glob.glob("static/*.js"))

    app_css = "".join(
        io.open(f, encoding="utf-8", errors="replace").read() for f in sorted(glob.glob("static/*.css")))
    for f in files:
        for m in re.finditer(r"(?is)<style[^>]*>(.*?)</style>",
                             io.open(f, encoding="utf-8", errors="replace").read()):
            app_css += m.group(1)
    appc = css_classes(app_css)

    tokens = {}
    bad_attrs = []
    for path in files:
        s = io.open(path, encoding="utf-8", errors="replace").read()
        for attr in BS4_ATTR:
            if attr in s and not path.endswith("core/legacy.html"):
                bad_attrs.append((attr, path))
        # 先剥离 Django 模板语法，避免 {% if a == "b" %} 的引号截断 class 捕获
        s = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", " ", s, flags=re.S)
        for m in CLASS_RE.finditer(s):
            for tok in m.group(1).split():
                tokens.setdefault(tok, set()).add(path)
        for m in DYN_RE.finditer(s):
            for tok in m.group(1).split():
                tokens.setdefault(tok, set()).add(path)

    banned, spacing, bulma, unknown = [], [], [], {}
    for tok, paths in sorted(tokens.items()):
        base = tok.split(":")[0]           # lg:col-3 → col-3（BS6 冒号断点）
        if tok.startswith("bi-"):
            continue
        legacy_only = all(p.endswith("core/legacy.html") for p in paths)
        if not legacy_only:
            # 只报「BS6 与项目 CSS 都没有」的：BS6 若仍保留同名类则不算 BS5 残留
            if base.startswith(BS5_BANNED) and base not in bs6 and base not in appc:
                banned.append((tok, sorted(paths)[:2]))
            if BS5_FONT.match(base):
                banned.append((tok, sorted(paths)[:2]))
            if BS4_SPACING.match(tok):
                spacing.append((tok, sorted(paths)[:2]))
        if BULMA_PAT.match(tok) and base not in bs6 and base not in appc:
            bulma.append((tok, sorted(paths)[:2]))
        if (base not in bs6 and base not in appc
                and not tok.startswith(("app-", "doc-", "rd-", "df-", "rdx-", "pv-",
                                        "rev-", "bo-", "ua-", "mp-", "rt-", "js-"))):
            unknown[tok] = sorted(paths)[:2]

    print("class token 总数: %d" % len(tokens))
    fail = False
    if bad_attrs:
        fail = True
        print("[红线] BS4 data-* 属性:")
        for attr, path in bad_attrs:
            print("   %-16s %s" % (attr, path))
    else:
        print("[通过] BS4 data-* 属性：无")
    for label, hits in (("BS5 禁用类", banned), ("BS4 间距类", spacing), ("Bulma 残留", bulma)):
        if hits:
            fail = True
            print("[红线] %s:" % label)
            for tok, ps in hits:
                print("   %-24s %s" % (tok, ", ".join(ps)))
        else:
            print("[通过] %s：无" % label)
    if unknown:
        print("[报告] 未知类（多为 JS 锚点，人工复核）:")
        for tok, ps in sorted(unknown.items()):
            print("   %-24s %s" % (tok, ", ".join(ps)))
    # ---------- 幽灵 CSS 令牌：var(--app-*) 引用必须有定义 ----------
    # themes.py 运行时注入的 --app-nav-*/--app-navbar-* 视为已定义（静态扫描看不到）。
    injected = set(re.findall(r'"(--app-[a-z0-9-]+):', io.open(
        'core/themes.py', encoding='utf-8', errors='replace').read()))
    local_defined = set(re.findall(r'(--app-[a-z0-9-]+)\s*:', app_css))
    app_used = set(re.findall(r'var\(\s*(--app-[a-z0-9-]+)', app_css))
    for f in files:
        app_used |= set(re.findall(
            r'var\(\s*(--app-[a-z0-9-]+)',
            io.open(f, encoding='utf-8', errors='replace').read()))
    ghost = sorted(
        v for v in app_used
        if v not in local_defined and v not in injected and v not in bs6
    )
    if ghost:
        fail = True
        print('[红线] 幽灵 CSS 令牌（引用未定义，背景/边框会透明）：')
        for v in ghost:
            print('   %-24s' % v)
    else:
        print('[通过] 幽灵 CSS 令牌：无')
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
