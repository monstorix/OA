"""前端 BS6 合规门禁（静态扫描，无浏览器依赖）。

由原 `tools/fe_audit.py` 完整迁入；脚本已退役，断言逻辑归 pytest 统一收集。

硬红线（失败）：
  A. BS5 禁用类名（btn-primary/form-check/col-md-* 等）出现在引 Bootstrap 的
     模板或 JS 里；BS4 间距类 mr-/ml-/pl-/pr-* 同样拦截
     （core/legacy.html 豁免——那是刻意不引框架的 IE 提示页）；
  B. BS4 的 data-* 属性（BS5 起统一为 data-bs-*）；
  C. Bulma 风格类（is-* / has-*）既不在 BS6 也不在项目 CSS 中；
  D. 幽灵 CSS 令牌：var(--app-*) 引用但从未定义。

报告项（不失败）：「未知类」清单——BS6 与项目 CSS（static/*.css + 模板内联
style）都找不到的 class token。多数是 JS 选择器锚点，供人工复核。
"""

from __future__ import annotations

import functools
import glob
import io
import os
import re
import warnings

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BS6_CSS = os.path.join(ROOT, "static", "vendor", "bootstrap6", "bootstrap.min.css")
STATIC = os.path.join(ROOT, "static")
TEMPLATES = os.path.join(ROOT, "templates")
THEMES = os.path.join(ROOT, "core", "themes.py")
LEGACY_PAGE = os.path.join("core", "legacy.html")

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


def _read(path: str) -> str:
    return io.open(path, encoding="utf-8", errors="replace").read()


def _scan_files() -> list[str]:
    files: list[str] = []
    for base, _dirs, names in os.walk(TEMPLATES):
        files += [os.path.join(base, name) for name in names if name.endswith(".html")]
    files += sorted(glob.glob(os.path.join(STATIC, "*.js")))
    return files


def _display(path: str) -> str:
    return os.path.relpath(path, ROOT)


def _css_classes(text: str) -> set[str]:
    out: set[str] = set()
    for sel, _body in RULE_RE.findall(text):
        for match in re.finditer(r"\.((?:[A-Za-z0-9_-]|\\.)+)", sel):
            out.add(match.group(1).replace("\\", "").split(":")[0])
    return out


@functools.lru_cache(maxsize=1)
def _scan() -> dict:
    bs6 = _css_classes(_read(BS6_CSS))
    files = _scan_files()

    app_css = "".join(
        _read(f) for f in sorted(glob.glob(os.path.join(STATIC, "*.css")))
    )
    texts: dict[str, str] = {}
    for path in files:
        text = _read(path)
        texts[path] = text
        for match in re.finditer(r"(?is)<style[^>]*>(.*?)</style>", text):
            app_css += match.group(1)
    appc = _css_classes(app_css)

    tokens: dict[str, set[str]] = {}
    bad_attrs: list[tuple[str, str]] = []
    for path in files:
        text = texts[path]
        for attr in BS4_ATTR:
            if attr in text and not _display(path).endswith(LEGACY_PAGE):
                bad_attrs.append((attr, _display(path)))
        # 先剥离 Django 模板语法，避免 {% if a == "b" %} 的引号截断 class 捕获
        text = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", " ", text, flags=re.S)
        for match in CLASS_RE.finditer(text):
            for tok in match.group(1).split():
                tokens.setdefault(tok, set()).add(_display(path))
        for match in DYN_RE.finditer(text):
            for tok in match.group(1).split():
                tokens.setdefault(tok, set()).add(_display(path))

    banned, spacing, bulma, unknown = [], [], [], {}
    for tok, paths in sorted(tokens.items()):
        base = tok.split(":")[0]           # lg:col-3 → col-3（BS6 冒号断点）
        if tok.startswith("bi-"):
            continue
        legacy_only = all(p.endswith(LEGACY_PAGE) for p in paths)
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

    # 幽灵 CSS 令牌：themes.py 运行时注入的 --app-nav-*/--app-navbar-* 视为已定义。
    injected = set(re.findall(r'"(--app-[a-z0-9-]+):', _read(THEMES)))
    local_defined = set(re.findall(r"(--app-[a-z0-9-]+)\s*:", app_css))
    app_used = set(re.findall(r"var\(\s*(--app-[a-z0-9-]+)", app_css))
    for path in files:
        app_used |= set(re.findall(r"var\(\s*(--app-[a-z0-9-]+)", texts[path]))
    ghost = sorted(v for v in app_used
                   if v not in local_defined and v not in injected and v not in bs6)

    return {
        "token_count": len(tokens),
        "bad_attrs": bad_attrs,
        "banned": banned,
        "spacing": spacing,
        "bulma": bulma,
        "unknown": unknown,
        "ghost": ghost,
    }


def _format(hits) -> str:
    return "\n".join("   %-24s %s" % (tok, ", ".join(paths)) for tok, paths in hits)


@pytest.mark.unit
def test_no_bs4_data_attributes():
    """BS4 的 data-toggle/target/dismiss/ride/parent 已统一为 data-bs-*。"""
    bad = _scan()["bad_attrs"]
    assert not bad, "BS4 data-* 属性（BS5 起统一为 data-bs-*）：\n%s" % _format(bad)


@pytest.mark.unit
def test_no_legacy_framework_classes():
    """BS5 禁用类 / BS4 间距类 / Bulma 残留都必须为 0。"""
    scan = _scan()
    problems = []
    for label, key in (("BS5 禁用类", "banned"), ("BS4 间距类", "spacing"),
                       ("Bulma 残留", "bulma")):
        for tok, paths in scan[key]:
            problems.append("   [%s] %-24s %s" % (label, tok, ", ".join(paths)))
    assert not problems, "旧框架类名残留：\n%s" % "\n".join(problems)


@pytest.mark.unit
def test_ghost_css_tokens_defined():
    """var(--app-*) 引用必须有定义（否则背景/边框会透明）。"""
    ghost = _scan()["ghost"]
    assert not ghost, "幽灵 CSS 令牌（引用未定义）：\n%s" % "\n".join(
        "   %s" % v for v in ghost)


@pytest.mark.unit
def test_page_titles_are_plain_text():
    """页头标题只放文字：返回链接与装饰图标不能塞进 h1。"""
    bad: list[str] = []
    for base, _dirs, names in os.walk(TEMPLATES):
        for name in names:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            text = _read(path)
            for match in re.finditer(r'<h1 class="app-page-title">(.*?)</h1>', text, re.S):
                inner = match.group(1)
                if "<i " in inner or "<a " in inner:
                    bad.append(_display(path))
                    break
    assert not bad, "页头标题夹带了图标或链接：\n%s" % "\n".join(
        "   %s" % path for path in bad)


@pytest.mark.unit
def test_flash_alert_conventions():
    """临时提示统一走 _flash.html：图标 + 正文容器 + BS6 关闭按钮 + 可选自动关闭。"""
    with open(os.path.join(TEMPLATES, "_flash.html"), encoding="utf-8") as fh:
        partial = fh.read()
    for token in ("app-alert-icon", "app-alert-body", 'data-bs-dismiss="alert"',
                  "data-auto-dismiss"):
        assert token in partial, "临时提示模板缺少 %s" % token

    with open(os.path.join(STATIC, "bs_ui.js"), encoding="utf-8") as fh:
        assert "data-auto-dismiss" in fh.read(), "临时提示未接入自动关闭"

    with open(os.path.join(TEMPLATES, "docs", "list.html"), encoding="utf-8") as fh:
        docs_list = fh.read()
    assert "app-scope-note" in docs_list, "可见范围应缩成页头短提示"
    assert "app-note" not in docs_list, "常驻筛选不应再占用独立整行提示条"
    assert 'data-bs-target="#docFilterModal"' in docs_list and "当前筛选" in docs_list
    assert "deniedToast" not in docs_list, "一次性提示不应再手工写超时移除"

    with open(os.path.join(TEMPLATES, "templates", "detail.html"), encoding="utf-8") as fh:
        detail = fh.read()
    assert '<details class="app-check">' not in detail, "模板体检不应再占用整行折叠条"
    assert 'data-bs-target="#tplCheckDialog"' in detail and 'id="tplCheckDialog"' in detail
    assert "检测到旧版单文件模板" not in detail, "旧版模板提示应与列表头合并"
    assert "file.missing_default" in detail and "已回退系统内置版式" in detail

    publish_styles = _read(os.path.join(TEMPLATES, "publish", "styles.html"))
    assert "_flash.html" in publish_styles, "公众号主题页提示条应复用 _flash.html"
    assert "bi-x-circle{% else %}" not in publish_styles, "公众号主题页不应手写提示条图标分支"


@pytest.mark.unit
def test_editor_fullscreen_layers_above_sticky_navigation():
    """全屏编辑器必须高于 sticky 两级导航，且脚本走 asset_version 缓存指纹。"""
    css = _read(os.path.join(STATIC, "app.css"))
    assert ".w-e-full-screen-container" in css
    assert "z-index: 1028" in css
    assert "body.editor-fullscreen .app-subnav" in css

    js = _read(os.path.join(STATIC, "doc_edit.js"))
    assert "querySelectorAll('.app-navbar, .app-subnav')" in js

    form = _read(os.path.join(TEMPLATES, "docs", "form.html"))
    assert "doc_edit.js' %}?v={{ asset_version }}" in form


@pytest.mark.unit
def test_editor_workbench_flex_height_constrains_long_content():
    """长稿件时编辑页固定一屏：左右栏同高，右栏靠 flex 独立滚动。"""
    css = _read(os.path.join(STATIC, "app.css"))
    assert "body[data-editor-page]" in css
    assert "height: 100dvh" in css
    assert ".doc-edit .doc-left-col,\n  .doc-edit .doc-side-col {\n    height: 100%;" in css
    assert ".doc-edit .doc-side-drawer .drawer-body" in css
    assert "max-height: none" in css
    # 桌面静态右栏需去掉 drawer 的 1030 层叠层级，避免压住页头下拉菜单
    assert ".doc-side-drawer {\n    --bs-drawer-box-shadow: none;\n    overflow: visible;" in css
    assert "    z-index: auto;\n  }\n}" in css

    form = _read(os.path.join(TEMPLATES, "docs", "form.html"))
    assert 'data-editor-page="1"' in form
    assert "doc-side-col" in form
    assert "doc-panel-toggle" in form
    assert "z-index:1040" not in form, "浮动面板按钮不应直接占用 dialog 层级"


@pytest.mark.unit
def test_responsive_breakpoints_match_bs6():
    """响应式断点需按 BS6（lg=1024 / 2xl=1536）实现，不沿用 BS5 的 992/991.98。

    覆盖全部页面级 CSS（app.css / rundown.css / publish_styles.css 等），避免新增页面
    绕开门禁继续写旧断点。
    """
    legacy_tokens = (
        "min-width: 992px", "max-width: 991.98px", "min-width: 1600px",
        "max-width: 767.98px", "max-width: 575.98px", "max-width: 1199.98px",
        "min-width: 1200px",
    )
    problems: list[str] = []
    for path in sorted(glob.glob(os.path.join(STATIC, "*.css"))):
        css = _read(path)
        for legacy in legacy_tokens:
            if legacy in css:
                problems.append("%s 仍使用旧断点写法：%s" % (_display(path), legacy))
        if re.search(r"@media[^{]*(?:max-width|min-width)\s*:", css):
            problems.append("%s 仍使用 max-width/min-width 媒体查询（应改 BS6 范围语法）"
                            % _display(path))
    assert not problems, "旧断点写法：\n%s" % "\n".join("   " + p for p in problems)
    api_docs = _read(os.path.join(TEMPLATES, "core", "api_docs.html"))
    assert "max-width: 991.98px" not in api_docs
    doc_edit_js = _read(os.path.join(STATIC, "doc_edit.js"))
    assert "max-width: 767.98px" not in doc_edit_js
    # 主要列表页统一采用 BS6 堆叠表格，移动端不再只靠隐藏列
    for rel in ("docs/list.html", "search/index.html", "rundown/list.html",
                "docs/archive.html"):
        html = _read(os.path.join(TEMPLATES, rel))
        assert "md:table-stacked" in html, "%s 未启用移动端堆叠表格" % rel


@pytest.mark.unit
def test_decorative_icons_are_hidden_from_assistive_tech():
    """`<i class="bi ...">` 装饰图标必须 aria-hidden，避免读屏重复朗读。"""
    tag_re = re.compile(r"<i\b[^>]*>", re.S)
    bad: list[str] = []
    for base, _dirs, names in os.walk(TEMPLATES):
        for name in names:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            text = _read(path)
            for match in tag_re.finditer(text):
                tag = match.group(0)
                if "bi-" not in tag and "bi " not in tag:
                    continue
                if "aria-hidden" in tag or "aria-label" in tag or "role=" in tag:
                    continue
                line = text[:match.start()].count("\n") + 1
                bad.append("%s:%d" % (_display(path), line))
    assert not bad, "装饰图标缺少 aria-hidden：\n%s" % "\n".join(
        "   %s" % item for item in bad[:40])


@pytest.mark.unit
def test_ui_visibility_uses_bs6_d_none():
    """可见性切换走 BS6 的 d-none，不再写内联 display 或 style.display。"""
    for path in glob.glob(os.path.join(TEMPLATES, "**", "*.html"), recursive=True):
        text = _read(path)
        assert not re.search(r'style="[^"]*display\s*:', text, re.I), \
            "%s 仍在使用内联 display" % os.path.relpath(path, ROOT)
    js = _read(os.path.join(STATIC, "doc_edit.js"))
    assert ".style.display" not in js


@pytest.mark.unit
def test_forms_use_bs6_native_validation():
    """表单走 BS6 的 data-bs-validate + is-invalid，不再使用 BS5 的 was-validated。"""
    js = _read(os.path.join(STATIC, "bs_ui.js"))
    for token in ("data-bs-validate", "is-invalid", "data-match", "aria-invalid"):
        assert token in js, "bs_ui.js 缺少表单校验能力：%s" % token

    forms = [
        ("core", "login.html"),
        ("account", "register.html"),
        ("account", "findpass.html"),
        ("account", "myinfo.html"),
        ("users", "form.html"),
        ("publish", "styles.html"),
    ]
    with open(os.path.join(ROOT, "static", "vendor", "bootstrap6", "bootstrap.min.css"),
              encoding="utf-8") as fh:
        bs6_css = fh.read()
    assert "was-validated" not in bs6_css, "BS6 已无 was-validated，请改用 data-bs-validate"

    for folder, name in forms:
        text = _read(os.path.join(TEMPLATES, folder, name))
        where = os.path.join(folder, name)
        assert "data-bs-validate" in text, "%s 未启用 BS6 表单校验" % where
        assert "novalidate" in text, "%s 未关闭浏览器默认校验气泡" % where
        assert "invalid-feedback" in text, "%s 缺少错误提示元素" % where
        assert 'maxlength="32"' not in text, "%s 密码长度仍为旧的 32" % where
        assert "6-32 位" not in text, "%s 仍提示旧的 6-32 位" % where


@pytest.mark.unit
def test_password_fields_match_server_policy():
    """前端密码字段与服务端 password_error 的 8-64 位保持一致，并校验两次一致。"""
    for name in ("register.html", "findpass.html", "myinfo.html"):
        text = _read(os.path.join(TEMPLATES, "account", name))
        assert 'minlength="8"' in text and 'maxlength="64"' in text, \
            "%s 密码长度未对齐服务端 8-64 位" % name
    text = _read(os.path.join(TEMPLATES, "users", "form.html"))
    assert 'minlength="8"' in text and 'maxlength="64"' in text, \
        "users/form.html 密码长度未对齐服务端 8-64 位"
    assert 'data-match="#reg-pass"' in _read(
        os.path.join(TEMPLATES, "account", "register.html"))
    assert 'data-match="#fp-np1"' in _read(
        os.path.join(TEMPLATES, "account", "findpass.html"))
    assert 'data-match="#mi-np1"' in _read(
        os.path.join(TEMPLATES, "account", "myinfo.html"))
    assert 'data-match="#u-pass"' in text


@pytest.mark.unit
def test_no_inline_event_handlers():
    """事件统一走 data-* 委托，模板不再写 onclick/onsubmit 等内联处理器。"""
    pattern = re.compile(
        r"\son(?:click|submit|change|input|load|focus|blur|keydown|keyup)\s*=", re.I)
    bad = []
    for path in glob.glob(os.path.join(TEMPLATES, "**", "*.html"), recursive=True):
        if pattern.search(_read(path)):
            bad.append(os.path.relpath(path, ROOT))
    assert not bad, "模板仍存在内联事件处理器：\n%s" % "\n".join(
        "   " + path for path in bad)


@pytest.mark.unit
def test_declarative_event_hooks_present():
    """分页、刷新与编辑器工具栏动作已改为声明式钩子。"""
    bs_ui = _read(os.path.join(STATIC, "bs_ui.js"))
    assert "data-page-go" in bs_ui and "data-reload" in bs_ui
    pagination = _read(os.path.join(TEMPLATES, "partials", "pagination_bs6.html"))
    assert pagination.count("data-page-go") == 2, "分页输入框与按钮都应声明 data-page-go"
    doc_edit = _read(os.path.join(STATIC, "doc_edit.js"))
    for token in ("data-docx", "toggleTagList"):
        assert token in doc_edit, "doc_edit.js 缺少声明式钩子：%s" % token
    form = _read(os.path.join(TEMPLATES, "docs", "form.html"))
    assert "onsubmit=" not in form and "v2Submit" not in form, \
        "保存校验应统一由 doc_edit.js 的 doSubmit 接管"
    assert "doc-history-entry" in form and 'id="docHistoryModal"' not in form, \
        "稿件记录应指向独立页面，不再使用编辑页弹窗"


@pytest.mark.unit
def test_no_inline_width_styles():
    """宽度统一走 CSS 类（BS6 的 w-* 与项目补齐的半档），模板不再写内联宽度。"""
    pattern = re.compile(r'style="[^"]*(?:width|min-width|max-width)\s*:', re.I)
    bad = []
    for path in glob.glob(os.path.join(TEMPLATES, "**", "*.html"), recursive=True):
        if pattern.search(_read(path)):
            bad.append(os.path.relpath(path, ROOT))
    assert not bad, "模板仍存在内联宽度：\n%s" % "\n".join(
        "   " + path for path in bad)


@pytest.mark.unit
def test_width_utilities_defined():
    """项目补齐的宽度刻度必须有定义，避免模板类名落空。"""
    css = _read(os.path.join(STATIC, "app.css"))
    for token in (".w-3-5", ".w-4-5", ".w-13", ".w-30", ".min-w-14",
                  ".max-w-14", ".max-w-18", ".app-pick-dialog"):
        assert token in css, "app.css 缺少宽度类 %s" % token


@pytest.mark.unit
def test_dialog_drawer_wiring_is_native():
    """dialog/drawer 走 BS6 原生接线：开关带 target/controls，弹层有名称与关闭按钮。"""
    trig_re = re.compile(r'<[a-z][^>]*?data-bs-toggle="(dialog|drawer)"[^>]*?>', re.S)
    dialog_re = re.compile(r'<dialog\b([^>]*)>(.*?)</dialog>', re.S)
    problems: list[str] = []
    for path in glob.glob(os.path.join(TEMPLATES, "**", "*.html"), recursive=True):
        where = os.path.relpath(path, ROOT)
        text = _read(path)
        for match in trig_re.finditer(text):
            kind, tag = match.group(1), match.group(0)
            target = re.search(r'data-bs-target="#([^"]+)"', tag)
            controls = re.search(r'aria-controls="([^"]+)"', tag)
            if not target:
                problems.append("%s: %s 开关缺 data-bs-target" % (where, kind))
            if not controls:
                problems.append("%s: %s 开关缺 aria-controls" % (where, kind))
            elif target and controls.group(1) != target.group(1):
                problems.append("%s: %s 开关 target 与 aria-controls 不一致" % (where, kind))
            if kind == "dialog" and 'aria-haspopup="dialog"' not in tag:
                problems.append("%s: dialog 开关缺 aria-haspopup" % where)
        for match in dialog_re.finditer(text):
            attrs, body = match.group(1), match.group(2)
            if "aria-labelledby=" not in attrs and "aria-label=" not in attrs:
                problems.append("%s: <dialog%s> 缺可访问名称" % (where, attrs[:60]))
            if 'class="btn-close"' not in body:
                problems.append("%s: <dialog%s> 缺关闭按钮" % (where, attrs[:60]))
    assert not problems, "dialog/drawer 接线不合规：\n%s" % "\n".join(
        "   " + problem for problem in problems)


@pytest.mark.unit
def test_dialog_dismiss_buttons_declare_type():
    """关闭按钮显式 type="button"，避免落在 form 内被当作提交。"""
    pattern = re.compile(
        r'<button\b[^>]*data-bs-dismiss="(?:dialog|drawer)"[^>]*>', re.S)
    bad: list[str] = []
    for path in glob.glob(os.path.join(TEMPLATES, "**", "*.html"), recursive=True):
        for match in pattern.finditer(_read(path)):
            if 'type="button"' not in match.group(0):
                bad.append(os.path.relpath(path, ROOT))
                break
    assert not bad, "关闭按钮缺少 type=\"button\"：\n%s" % "\n".join(
        "   " + path for path in bad)


@pytest.mark.unit
def test_editor_local_draft_and_leave_guard_wiring():
    """编辑页必须有本机草稿入口/状态，且锁释放不能挂在可取消的 beforeunload 上。"""
    form = _read(os.path.join(TEMPLATES, "docs", "form.html"))
    for token in ('id="draftBanner"', 'id="draftRestore"', 'id="draftDiscard"',
                  'id="draftStatus"', 'id="draftStatusText"', 'id="docBack"',
                  "data-user-id="):
        assert token in form, "编辑页缺少 %s" % token

    js = _read(os.path.join(STATIC, "doc_edit.js"))
    for token in ("oa:docdraft:", "beforeunload", "visibilitychange", "requestSubmit"):
        assert token in js, "编辑页脚本缺少 %s" % token

    collab = _read(os.path.join(STATIC, "docs_collab.js"))
    assert "addEventListener('beforeunload', release)" not in collab, \
        "锁释放不能挂在 beforeunload（用户取消离开时会误释放）"
    assert "addEventListener('pagehide', release)" in collab


@pytest.mark.unit
def test_editor_save_status_and_stale_lock_wiring():
    """页头副标题承载保存状态，版本过期时软禁用编辑区与缓冲更新需有静态锚点。"""
    form = _read(os.path.join(TEMPLATES, "docs", "form.html"))
    assert 'id="draftStatus"' in form and "data-saved-text=" in form
    assert 'id="draftStatusText"' in form
    assert "尚未保存到服务器" in form and "已保存到服务器" in form
    assert 'id="repListBox"' in form
    css = _read(os.path.join(STATIC, "app.css"))
    assert ".doc-edit.doc-stale-lock" in css
    edit_js = _read(os.path.join(STATIC, "doc_edit.js"))
    assert "window.docSetStaleLock" in edit_js
    assert "window.docIsDirty" in edit_js
    collab = _read(os.path.join(STATIC, "docs_collab.js"))
    assert "UPDATE_STABLE_MS" in collab and "UPDATE_MAX_WAIT_MS" in collab
    assert "docUpdateBanner" in collab and "暂不更新" in collab


@pytest.mark.unit
def test_editor_tag_picker_separates_selected_and_filter():
    """已选标签与筛选框之间要有间距和搜索图标，避免标签贴住输入框。"""
    form = _read(os.path.join(TEMPLATES, "docs", "form.html"))
    assert 'id="tagSelBox" class="d-flex flex-wrap gap-2"' in form
    assert 'class="input-group input-group-sm flex-grow-1"' in form
    assert 'id="tagSearch"' in form and "bi-search" in form

    css = _read(os.path.join(STATIC, "app.css"))
    assert ".doc-edit #tagSelBox:empty" in css
    assert ".doc-edit #tagSelBox:not(:empty)" in css
    assert "margin-bottom: .5rem" in css


@pytest.mark.unit
def test_editor_chips_share_compact_height_and_font_size():
    """合作记者与标签芯片高度、字号一致，内部移除按钮不再撑高芯片。"""
    js = _read(os.path.join(STATIC, "doc_edit.js"))
    css = _read(os.path.join(STATIC, "app.css"))
    assert "doc-rep-chip d-inline-flex align-items-center gap-1 border" in js
    assert "btn-text theme-secondary btn-xs px-1 py-0 chip-x" in js
    assert "btn-sm px-1 py-0" not in js
    assert ".doc-edit .doc-rep-chip {" in css
    assert ".doc-edit .chip-x" in css
    assert "--bs-btn-min-height: 0" in css


@pytest.mark.unit
def test_badge_tint_chips_unified_across_editor_and_list():
    """编辑页与列表页的平台/标签统一为同一套柔和芯片（尺寸、描边、图标间距）。"""
    css = _read(os.path.join(STATIC, "app.css"))
    assert ".app-badge-tint {" in css
    assert "--bs-badge-gap: .25rem;" in css
    assert "--bs-badge-padding-x: .5rem;" in css
    assert "--bs-badge-padding-y: .1875rem;" in css
    assert "--bs-badge-font-size: .8125rem;" in css
    assert "--bs-badge-font-weight: 500;" in css
    assert "--bs-badge-border-radius: .5rem;" in css
    assert "min-height: 1.75rem;" in css
    assert "border-color: color-mix(in srgb, currentColor 16%, transparent);" in css

    js = _read(os.path.join(STATIC, "doc_edit.js"))
    assert "badge app-badge-tint tag-cand d-inline-flex" in js
    assert "tag-cand border-0" not in js

    chips = _read(os.path.join(TEMPLATES, "docs/_doc_row_chips.html"))
    assert '<i class="bi {{ row.platform_icon }}" aria-hidden="true"></i>' in chips
    assert 'bi-hash{% endif %}" aria-hidden="true"></i>' in chips
    for path in ("scores/index.html", "docs/_doc_row_meta.html"):
        text = _read(os.path.join(TEMPLATES, path))
        assert 'docs/_doc_row_chips.html' in text
    for path in ("docs/list.html", "search/index.html"):
        text = _read(os.path.join(TEMPLATES, path))
        assert 'docs/_doc_row_meta.html' in text
    tags_list = _read(os.path.join(TEMPLATES, "tags", "list.html"))
    assert 'bi-hash{% endif %}" aria-hidden="true"></i>' in tags_list
    maint = _read(os.path.join(TEMPLATES, "tags", "maint.html"))
    assert '<i class="bi {{ p.icon }}" aria-hidden="true"></i>' in maint
    rules = _read(os.path.join(TEMPLATES, "tags", "rules.html"))
    assert "ruleGenMarker" in rules and "ruleGenName" in rules
    tags_js = _read(os.path.join(STATIC, "tags_list.js"))
    assert "' me-1'" not in tags_js


@pytest.mark.unit
def test_editor_platform_switch_uses_soft_chip_style():
    """编辑页平台单选改为与侧栏芯片同高的浅底开关，不再使用实心主题蓝按钮。"""
    form = _read(os.path.join(TEMPLATES, "docs", "form.html"))
    assert "doc-platform-switch" in form
    assert "btn-check btn-outline theme-primary btn-sm doc-platform-opt" in form
    assert "--doc-platform-color: {{ item.color }}" in form
    assert 'class="bi {{ item.icon }}"' in form

    css = _read(os.path.join(STATIC, "app.css"))
    assert ".doc-edit .doc-platform-switch" in css
    assert ".doc-edit .doc-platform-opt" in css
    assert ".doc-edit .doc-platform-switch .doc-platform-opt:has(input:checked)" in css
    assert "--bs-btn-min-height: 1.75rem" in css
    assert "--bs-btn-active-bg: var(--doc-platform-color" in css


@pytest.mark.unit
def test_editor_inline_removal_and_batch_selection_stay_in_sync():
    """行内移除与批量勾选需同步底层状态和外围控件，避免界面停留在旧状态。"""
    js = _read(os.path.join(STATIC, "doc_edit.js"))
    assert "collaboratorSet.delete(uid);" in js
    assert "originalMainSuppressed = true" in js
    assert "doc:classify-context-changed" in js

    batch = _read(os.path.join(STATIC, "classify_batch.js"))
    assert "function syncAllBox()" in batch
    assert "tableBody.addEventListener('change'" in batch
    assert "allBox.indeterminate" in batch


@pytest.mark.unit
def test_pagination_jump_stays_compact():
    """页码跳转不能沿用 input-group 的 width:100%，否则会撑满分页行并换行。"""
    partial = _read(os.path.join(TEMPLATES, "partials", "pagination_bs6.html"))
    assert "input-group input-group-sm page-jump" in partial

    css = _read(os.path.join(STATIC, "app.css"))
    assert ".page-jump {" in css
    assert "flex: 0 0 auto" in css
    assert ".page-jump .page-jump-input" in css


@pytest.mark.unit
def test_copy_avoids_mechanical_wording():
    """界面说明文字避免「XX负责做什么 / 用来做什么」式机器腔。"""
    banned = ("系统负责", "只负责", "用来", "补位", "幂等", "映射入口", "二次展开",
              "附属设施", "权限位", "灰色项", "以下组合")
    hits: list[str] = []
    for base, _dirs, names in os.walk(TEMPLATES):
        for name in names:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            text = _read(path)
            # 模板注释里的内部说明不算界面文案
            text = re.sub(r"\{#.*?#\}|\{%\s*comment\s*%\}.*?\{%\s*endcomment\s*%\}",
                          " ", text, flags=re.S)
            for word in banned:
                if word in text:
                    hits.append("%s: %s" % (_display(path), word))
    assert not hits, "界面文案出现机械化表述：\n%s" % "\n".join("   %s" % h for h in hits)


@pytest.mark.unit
def test_page_subtitle_is_single_and_in_header():
    """副标题只提示页面功能：每页至多一处，且必须位于页头标题区内。"""
    sub_re = re.compile(r'class="[^"]*\bapp-page-sub\b[^"]*"')
    header_re = re.compile(r'<header class="app-page-header">.*?</header>', re.S)
    bad: list[str] = []
    for base, _dirs, names in os.walk(TEMPLATES):
        for name in names:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            text = _read(path)
            text = re.sub(r"\{#.*?#\}|\{%\s*comment\s*%\}.*?\{%\s*endcomment\s*%\}",
                          " ", text, flags=re.S)
            count = len(sub_re.findall(text))
            if count > 1:
                bad.append("%s: 出现 %d 处副标题" % (_display(path), count))
                continue
            if count == 1:
                header = header_re.search(text)
                if not header or not sub_re.search(header.group(0)):
                    bad.append("%s: 副标题未放在页头标题区" % _display(path))
    assert not bad, "副标题使用不规范：\n%s" % "\n".join("   %s" % item for item in bad)


@pytest.mark.unit
def test_page_header_uses_headline_wrapper():
    """页头标题与副标题统一放进 app-page-headline，长副标题才受省略约束。"""
    header_re = re.compile(r'<header class="app-page-header[^"]*">(.*?)</header>', re.S)
    bad: list[str] = []
    for base, _dirs, names in os.walk(TEMPLATES):
        for name in names:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            text = _read(path)
            for match in header_re.finditer(text):
                if "app-page-headline" not in match.group(1):
                    bad.append("%s: 页头缺少 app-page-headline" % _display(path))
    assert not bad, "页头标题区结构不规范：\n%s" % "\n".join("   %s" % b for b in bad)


@pytest.mark.unit
def test_static_assets_use_asset_version():
    """项目静态资源统一带 asset_version，避免发版后缓存旧 CSS/JS。"""
    static_re = re.compile(
        r"""\{%\s*static\s+['"][^'"]+\.(?:css|js)['"]\s*%\}"""
        r"""(?!\?v=\{\{\s*asset_version\s*\}\})"""
    )
    bad: list[str] = []
    for base, _dirs, names in os.walk(TEMPLATES):
        for name in names:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            text = _read(path)
            for match in static_re.finditer(text):
                line = text[:match.start()].count("\n") + 1
                bad.append("%s:%d 缺少 asset_version" % (_display(path), line))
    assert not bad, "静态资源缓存指纹缺失：\n%s" % "\n".join("   %s" % b for b in bad)


@pytest.mark.unit
def test_wechat_marker_rows_are_content_sized():
    """标记关键词行必须按内容高度排布。

    `.ws-marker` 一旦带上 `height: 100%`，在 BS6 的 flex 列式 `.card-body` 里每行都会撑满
    整张卡片，第一行填满操作区后其余行以同样尺寸继续向下堆叠，直接把页面挤出可视区。
    """
    css = _read(os.path.join(STATIC, "publish_styles.css"))
    for selector, body in RULE_RE.findall(css):
        if ".ws-marker" not in selector:
            continue
        assert "height: 100%" not in body, \
            "标记行不应设置 height:100%：%s" % selector.strip().replace("\n", " ")


@pytest.mark.unit
def test_wechat_preview_area_has_single_framed_box():
    """预览区卡片内只保留一层「纸张」边框。

    舞台（`.ws-preview-stage`）再画边框/圆角/背景就成了卡片套卡片；同时 flex 居中
    叠加 `overflow: auto` 会让超宽内容的左侧溢出不可达。内置主题列表同理。
    """
    css = _read(os.path.join(STATIC, "publish_styles.css"))
    for selector, body in RULE_RE.findall(css):
        sel = selector.strip().replace("\n", " ")
        if ".ws-preview-stage" in sel and ".ws-preview-paper" not in sel:
            for banned in ("border:", "border-radius:", "background"):
                assert banned not in body, "预览舞台不应再画外框（%s）：%s" % (banned, sel)
            assert "display: flex" not in body, "预览舞台应使用块级滚动容器：%s" % sel
        if sel.startswith(".ws-builtin"):
            assert "border" not in body, "内置主题不应在卡片内再套边框盒：%s" % sel


@pytest.mark.unit
def test_unknown_class_report():
    """报告项：BS6 与项目 CSS 都找不到的 class token（多为 JS 锚点），人工复核。"""
    scan = _scan()
    assert scan["token_count"], "没有扫到任何 class token，检查器可能失效"
    if scan["unknown"]:
        listed = "; ".join(sorted(scan["unknown"])[:20])
        warnings.warn("%d 个未知 class token（多为 JS 选择器锚点）：%s"
                      % (len(scan["unknown"]), listed), stacklevel=2)



@pytest.mark.unit
def test_batch_toolbar_sticks_below_subnav_without_crossing_navigation_layers():
    css = _read(os.path.join(STATIC, "app.css"))
    start = css.index("#boBar {")
    block = css[start:css.index("}", start)]
    assert "position: sticky" in block
    assert "top: calc(var(--app-navbar-h, 3.4rem) + 2.625rem)" in block
    assert "z-index: 20" in block
    assert "bottom:" not in block
    # 主栏 1010、副导航 1025；批量条必须低于两者，避免向上滚动时从导航缝隙露出
    assert "z-index: 20" in block
