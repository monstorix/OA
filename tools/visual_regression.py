#!/usr/bin/env python3
"""跨断点截图回归与视觉走查（真实浏览器）。

覆盖 360 / 375 / 390 / 768 / 1024 / 1440 / 1920 七个宽度，逐个打开稿件库（含筛选态与
编辑页）、检索、系统日志、内容编发（主题列表/安装指引/设计器）、我的资料、站点设置
（含配色）、标签库、API 令牌、串联单编排等关键页面，完成三类检查：

  1. 布局走查：页面横向溢出、被裁切到视口外的元素、移动端底部核心导航；
  2. 触控走查：粗指针环境下主要操作控件是否达到 44px 触控高度；
  3. 截图回归：当前截图与 `.screenshots/visual/baseline/` 做像素对比，
     超出阈值时输出差异图并以非零退出。

用法：
    cd <仓库根> && python3 tools/visual_regression.py
    python3 tools/visual_regression.py --update-baseline   # 重建基线
    python3 tools/visual_regression.py --breakpoints 360,390,1440
    python3 tools/visual_regression.py --pages docs,publish-guide
    python3 tools/visual_regression.py --threshold 0.01 --pixel-threshold 20
    python3 tools/visual_regression.py --dark        # 暗色模式（跟随系统偏好）走查

依赖：playwright（pip install playwright && playwright install chromium）与
Pillow（用于像素对比）。缺 playwright 时打印提示并以 0 退出（不阻塞本地开发）。
未建立基线时首次运行会把当前截图保存为基线，后续运行再对比。
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
import time
import urllib.request

V2 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if V2 not in sys.path:
    sys.path.insert(0, V2)

BREAKPOINTS = (
    ("360", 360, 800),
    ("375", 375, 812),
    ("390", 390, 844),
    ("768", 768, 1024),
    ("1024", 1024, 768),
    ("1440", 1440, 900),
    ("1920", 1920, 1080),
)
DEFAULT_BREAKPOINTS = ",".join(name for name, _width, _height in BREAKPOINTS)
DEFAULT_SHOTS = os.path.join(V2, ".screenshots", "visual")
STATIC_PAGES = (
    ("docs", "/docs/"),
    ("docs-filter", "/docs/?scope=all&status=1&pool=all"),
    ("search", "/search/?q=1"),
    ("recycle", "/docs/recycle/"),
    ("archive", "/docs/archive/"),
    ("scores", "/scores/"),
    ("logs", "/logs/"),
    ("rundown", "/rundown/"),
    ("publish-styles", "/publish/styles/"),
    ("publish-guide", "/publish/"),
    ("manage", "/manage/"),
    ("api-docs", "/api/"),
    ("myinfo", "/myinfo/"),
    ("site", "/site/"),
    ("site-theme", "/site/?tab=theme"),
    ("tags", "/tags/"),
    ("tags-rules", "/tags/rules/"),
    ("tags-maint", "/tags/maint/"),
    ("tags-cleanup", "/tags/cleanup/"),
    ("templates", "/templates/"),
    ("columns", "/columns/"),
    ("templates-bindings", "/templates/bindings/"),
    ("templates-tokens", "/templates/tokens/"),
    ("templates-type", "/templates/type/rundown/?tab=files&fmt=docx"),
    ("api-tokens", "/api-tokens/"),
    ("oauth-clients", "/api-tokens/oauth/"),
    ("account-tokens", "/account/tokens/"),
    ("account-auth", "/account/authorizations/"),
    ("roles", "/roles/"),
    ("roles-users", "/roles/?view=users"),
    ("review", "/review/"),
)

# 关键弹窗/展开态：在页面加载后先触发，再测量与截图（覆盖弹窗打开态）。
DIALOG_ACTIONS = {
    "docs-filter-dialog": ("click", '[data-bs-target="#docFilterModal"]'),
    "rule-editor-dialog": ("click", 'button[data-bs-target="#ruleEditor"]'),
    "api-token-range": ("check", 'input[name="docs_mode"][value="restricted"]'),
}

MEASURE_JS = r"""() => {
  const vw = window.innerWidth;
  const doc = document.documentElement;
  const overflow = Math.round(doc.scrollWidth - doc.clientWidth);

  const visible = (el) => {
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };

  const inScrollableX = (el) => {
    let p = el.parentElement;
    while (p && p !== document.body) {
      const ox = getComputedStyle(p).overflowX;
      if (ox === 'auto' || ox === 'scroll') { return true; }
      p = p.parentElement;
    }
    return false;
  };

  const labelOf = (el) => String(
    el.textContent || el.getAttribute('aria-label') || el.getAttribute('title') || ''
  ).trim().slice(0, 24);

  const clipped = [];
  document.querySelectorAll('body *').forEach((el) => {
    if (el.closest('dialog:not([open])')) { return; }
    const cls = String(el.className || '');
    if (cls.indexOf('visually-hidden') >= 0 || cls.indexOf('sr-only') >= 0) { return; }
    if (!visible(el) || inScrollableX(el)) { return; }
    const r = el.getBoundingClientRect();
    if (r.right > vw + 1 || r.left < -1) {
      clipped.push({
        tag: el.tagName.toLowerCase(),
        cls: cls.slice(0, 48),
        left: Math.round(r.left),
        right: Math.round(r.right),
        text: labelOf(el),
      });
    }
  });

  const touchSel = [
    '.btn-solid', '.btn-outline', '.btn-subtle', '.btn-text', '.btn-icon',
    '.btn-close', '.app-page-back', '.form-control:not(textarea)', '.form-select',
    '.app-mobile-nav-item', '.btn-check', '.menu-item',
    '.app-subnav .nav-link', '.app-settings-nav .nav-link', '.app-perm-nav .nav-link',
    '.ds-tab', '.ds-width-btn', '.ds-choice', '.ds-asset-chip',
    '.ds-layer-item', '.ds-link-btn', '.pg-more summary', '.pg-admin summary',
    '.app-theme-swatch', '.app-bg-swatch', '.form-field',
  ].join(',');
  const touchFailures = [];
  document.querySelectorAll(touchSel).forEach((el) => {
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') { return; }
    if (el.closest('dialog:not([open])')) { return; }
    if (!visible(el)) { return; }
    const r = el.getBoundingClientRect();
    if (r.height + 0.5 < 44) {
      touchFailures.push({
        tag: el.tagName.toLowerCase(),
        cls: String(el.className || '').slice(0, 48),
        h: Math.round(r.height * 10) / 10,
        text: labelOf(el),
      });
    }
  });

  const navEl = document.querySelector('.app-mobile-nav');
  const nav = { present: !!navEl, visible: false, items: 0, label: '', height: 0,
                position: '', bottomGap: null };
  if (navEl) {
    nav.visible = visible(navEl);
    nav.items = navEl.querySelectorAll('.app-mobile-nav-item').length;
    nav.label = navEl.getAttribute('aria-label') || '';
    if (nav.visible) {
      const r = navEl.getBoundingClientRect();
      nav.height = Math.round(r.height);
      nav.position = getComputedStyle(navEl).position;
      nav.bottomGap = Math.round(window.innerHeight - r.bottom);
    }
  }

  return {
    vw: vw,
    vh: window.innerHeight,
    overflow: overflow,
    clippedCount: clipped.length,
    clipped: clipped.slice(0, 5),
    touchFailureCount: touchFailures.length,
    touchFailures: touchFailures.slice(0, 10),
    nav: nav,
  };
}"""


def image_diff(current, baseline, pixel_threshold: int = 16):
    """对比两张 PIL 图片，返回 (变化像素占比, 差异图对象或 None)。

    尺寸不同视为完全变化并返回 None 差异图；逐通道最大差值超过
    pixel_threshold 才算变化像素，避免字体抗锯齿造成噪声。
    """
    from PIL import Image, ImageChops

    if current.size != baseline.size:
        return 1.0, None
    left = current.convert("RGB")
    right = baseline.convert("RGB")
    diff = ImageChops.difference(left, right)
    r, g, b = diff.split()
    strongest = ImageChops.lighter(ImageChops.lighter(r, g), b)
    mask = strongest.point(lambda value: 255 if value > pixel_threshold else 0)
    total = current.size[0] * current.size[1]
    changed = mask.histogram()[255]
    ratio = (changed / total) if total else 0.0
    if not changed:
        return 0.0, None
    red = Image.new("RGB", current.size, (220, 38, 38))
    preview = left.copy()
    preview.paste(Image.blend(left, red, 0.55), mask=mask)
    return ratio, preview


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="跨断点截图回归与视觉走查")
    parser.add_argument("--target", choices=("local", "test", "prod"), default="local",
                        help="local=当前环境（默认）；test=克隆测试库；prod=生产库")
    parser.add_argument("--config", default="", help="自定义 PostgreSQL TOML 配置")
    parser.add_argument("--breakpoints", default=DEFAULT_BREAKPOINTS,
                        help="逗号分隔的断点宽度，默认 %s" % DEFAULT_BREAKPOINTS)
    parser.add_argument("--pages", default="", help="逗号分隔的页面标签，空=全部")
    parser.add_argument("--shots-dir", default=DEFAULT_SHOTS, help="截图根目录")
    parser.add_argument("--threshold", type=float, default=0.005,
                        help="允许的变化像素占比（默认 0.005 即 0.5%%）")
    parser.add_argument("--pixel-threshold", type=int, default=16,
                        help="单像素通道差阈值（默认 16）")
    parser.add_argument("--dark", action="store_true",
                        help="以系统暗色偏好走查并存入 dark-baseline/dark-current")
    parser.add_argument("--update-baseline", action="store_true",
                        help="用当前截图覆盖基线")
    parser.add_argument("--port", type=int, default=int(os.environ.get("VISUAL_PORT", "8882")),
                        help="本地 runserver 端口（默认 8882）")
    return parser


def _parse_breakpoints(raw: str) -> list[tuple[str, int, int]]:
    known = {name: (name, width, height) for name, width, height in BREAKPOINTS}
    selected: list[tuple[str, int, int]] = []
    for token in (part.strip() for part in raw.split(",") if part.strip()):
        if token not in known:
            raise SystemExit("未知断点 %s；可选：%s" % (token, ", ".join(known)))
        selected.append(known[token])
    if not selected:
        raise SystemExit("至少选择一个断点")
    return selected


def _build_pages() -> list[tuple[str, str]]:
    import base64
    import hashlib
    from urllib.parse import urlencode

    from core.models import Doc, OAuthClient, Rundown, WeChatStyle

    doc = Doc.objects.order_by("-id").first()
    editor = "/docs/%d/edit/" % doc.id if doc else "/docs/new/"
    style = WeChatStyle.objects.order_by("id").first()
    designer = "/publish/styles/designer/?base=standard"
    if style:
        designer = "/publish/styles/designer/?style_id=%d" % style.id
    rundown = Rundown.objects.order_by("-id").first()
    rundown_edit = (
        "/rundown/%d/edit/" % rundown.id if rundown else "/rundown/"
    )
    pages: list[tuple[str, str]] = []
    for label, path in STATIC_PAGES:
        pages.append((label, path))
        if label == "docs":
            pages.append(("docs-edit", editor))
            if doc:
                pages.append(("docs-history", "/docs/%d/history/" % doc.id))
            pages.append(("docs-filter-dialog", "/docs/"))
        if label == "publish-guide":
            pages.append(("publish-designer", designer))
        if label == "tags":
            pages.append(("rule-editor-dialog", "/tags/rules/"))
        if label == "api-tokens":
            pages.append(("api-token-range", "/api-tokens/new/"))
    pages.append(("rundown-edit", rundown_edit))

    client = OAuthClient.objects.filter(enabled=True).first()
    if client and client.redirect_uris:
        scopes = [item.strip() for item in (client.allowed_scopes or "").split(",") if item.strip()]
        if scopes:
            verifier = "oa-visual-regression-pkce-verifier-0123456789abcdef"
            challenge = base64.urlsafe_b64encode(
                hashlib.sha256(verifier.encode("ascii")).digest()
            ).rstrip(b"=").decode("ascii")
            query = urlencode({
                "response_type": "code",
                "client_id": client.client_id,
                "redirect_uri": client.redirect_uris[0],
                "scope": scopes[0],
                "state": "visual-regression",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            })
            pages.append(("oauth-authorize", "/oauth/authorize/?" + query))
    return pages


def _wait_server(base: str, timeout: float = 25.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/login/", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.4)
    return False


def _cookie(base_host: str, session_key: str, cookie_name: str) -> dict:
    return {
        "name": cookie_name, "value": session_key,
        "domain": base_host, "path": "/",
    }


def _compare_shot(args, current_path: str, baseline_path: str, diff_path: str) -> tuple[str, float | None]:
    """保存或对比单张截图，返回 (状态, 差异占比或 None)。"""
    from PIL import Image

    if args.update_baseline or not os.path.exists(baseline_path):
        os.makedirs(os.path.dirname(baseline_path), exist_ok=True)
        with Image.open(current_path) as image:
            image.save(baseline_path)
        return ("updated" if args.update_baseline else "created", None)

    with Image.open(current_path) as current, Image.open(baseline_path) as baseline:
        ratio, preview = image_diff(current, baseline, args.pixel_threshold)
    if preview is not None and ratio > args.threshold:
        os.makedirs(os.path.dirname(diff_path), exist_ok=True)
        preview.save(diff_path)
    return ("compared", ratio)


def _run(args) -> int:
    if importlib.util.find_spec("playwright") is None:
        print("未安装 playwright；请先执行：pip install playwright && playwright install chromium")
        return 0
    try:
        import PIL  # noqa: F401
    except ImportError:
        print("未安装 Pillow，无法做截图对比；请先执行：pip install pillow")
        return 0

    from tools._env import load_dotenv
    from tools._target import describe_target, prepare_target

    os.chdir(V2)
    load_dotenv(os.path.join(V2, ".env"))
    target_label, target_path, target_conf, _forced = prepare_target(
        args.target, args.config)
    print("目标环境：%s" % describe_target(target_label, target_path, target_conf))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings_postgres")
    os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "1")

    import django
    django.setup()

    from core.auth import populate_session
    from core.models import OAUser
    from django.conf import settings
    from django.contrib.sessions.backends.signed_cookies import SessionStore
    from playwright.sync_api import sync_playwright

    from tools.target_user import admin_uid

    breakpoints = _parse_breakpoints(args.breakpoints)
    all_pages = _build_pages()
    selected_labels = [part.strip() for part in args.pages.split(",") if part.strip()]
    if selected_labels:
        known = {label for label, _path in all_pages}
        unknown = [label for label in selected_labels if label not in known]
        if unknown:
            raise SystemExit("未知页面标签：%s；可选：%s" % (
                ", ".join(unknown), ", ".join(sorted(known))))
        pages = [(label, path) for label, path in all_pages if label in selected_labels]
    else:
        pages = all_pages

    base = "http://127.0.0.1:%d" % args.port
    shots_dir = os.path.abspath(args.shots_dir)
    prefix = "dark-" if args.dark else ""
    current_root = os.path.join(shots_dir, prefix + "current")
    baseline_root = os.path.join(shots_dir, prefix + "baseline")
    diff_root = os.path.join(shots_dir, prefix + "diff")
    os.makedirs(current_root, exist_ok=True)

    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=admin_uid()))
    store.save()

    failures: list[str] = []
    server = subprocess.Popen(
        [sys.executable, "manage.py", "runserver", str(args.port), "--noreload",
         "--insecure", "--verbosity", "0"],
        cwd=V2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        if not _wait_server(base):
            print("dev server 未启动（端口 %d）" % args.port)
            return 1
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for name, width, height in breakpoints:
                touch = width < 768
                context_kwargs = {
                    "viewport": {"width": width, "height": height},
                    "has_touch": touch,
                }
                if args.dark:
                    context_kwargs["color_scheme"] = "dark"
                if width < 576:
                    context_kwargs["is_mobile"] = True
                for label, path in pages:
                    ctx = browser.new_context(**context_kwargs)
                    ctx.add_cookies([_cookie("127.0.0.1", store.session_key,
                                             settings.SESSION_COOKIE_NAME)])
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda exc, bucket=errors: bucket.append(str(exc)))
                    response = page.goto(base + path, wait_until="load", timeout=60000)
                    if label == "publish-designer":
                        try:
                            page.wait_for_selector(".ds-stage", timeout=5000)
                        except Exception:  # noqa: BLE001
                            pass
                        page.wait_for_timeout(700)
                    else:
                        page.wait_for_timeout(350)

                    action_error = ""
                    action = DIALOG_ACTIONS.get(label)
                    if action:
                        kind, selector = action
                        try:
                            target = page.locator(selector).first
                            if kind == "click":
                                target.click()
                            elif kind == "check":
                                target.check(force=True)
                            page.wait_for_timeout(300)
                        except Exception as exc:  # noqa: BLE001
                            action_error = "弹窗触发失败：%s" % str(exc).splitlines()[0]

                    # 先测量再截图：Chromium 在 full_page 截图后会重置触控/指针媒体模拟，
                    # 若放在截图之后，粗指针触控检查会把 44px 误判成桌面尺寸。
                    data = page.evaluate(MEASURE_JS)
                    shot_rel = os.path.join(name, "%s.png" % label)
                    current_path = os.path.join(current_root, shot_rel)
                    os.makedirs(os.path.dirname(current_path), exist_ok=True)
                    page.screenshot(path=current_path, full_page=True)
                    status = response.status if response is not None else 0
                    current_url = page.url

                    problems: list[str] = []
                    if action_error:
                        problems.append(action_error)
                    if status >= 400:
                        problems.append("HTTP %s" % status)
                    if "/login/" in current_url and not path.startswith("/login"):
                        problems.append("被重定向到登录页")
                    if errors:
                        problems.append("JS 异常：%s" % errors[0])
                    if data["overflow"] > 1:
                        problems.append("横向溢出 %spx" % data["overflow"])
                    if data["clippedCount"]:
                        first = data["clipped"][0]
                        problems.append("被裁切元素 %d 个，首个 %s.%s [%s,%s] %s" % (
                            data["clippedCount"], first.get("tag"), first.get("cls"),
                            first.get("left"), first.get("right"), first.get("text")))
                    if touch and data["touchFailureCount"]:
                        first = data["touchFailures"][0]
                        problems.append("触控高度不足 %d 个，首个 %s.%s h=%s %s" % (
                            data["touchFailureCount"], first.get("tag"), first.get("cls"),
                            first.get("h"), first.get("text")))
                    nav = data["nav"]
                    if width < 576:
                        if not nav["visible"]:
                            problems.append("移动底部导航未显示")
                        elif nav["items"] < 3:
                            problems.append("移动底部导航入口不足：%d" % nav["items"])
                        elif nav["position"] != "fixed" or nav["height"] < 48:
                            problems.append("移动底部导航固定/高度异常：%s/%s" % (
                                nav["position"], nav["height"]))
                    elif nav["visible"]:
                        problems.append("宽度 >=576 仍显示移动底部导航")

                    # 每页只保留前几条问题，避免输出过长
                    if problems:
                        failures.append("[%s %sx%s] %s：%s" % (
                            name, width, height, label, "；".join(problems[:4])))
                        print("  ✗ %-4s %-18s %s" % (name, label, "；".join(problems[:4])))
                    else:
                        print("  ✓ %-4s %-18s overflow=0 nav=%s" % (
                            name, label, "on" if nav["visible"] else "off"))

                    shot_state, ratio = _compare_shot(
                        args,
                        current_path,
                        os.path.join(baseline_root, shot_rel),
                        os.path.join(diff_root, shot_rel),
                    )
                    if shot_state == "updated":
                        pass
                    elif shot_state == "created":
                        print("       已生成基线 %s" % shot_rel)
                    elif ratio is not None:
                        if ratio > args.threshold:
                            failures.append("[%s %sx%s] %s 截图差异 %.3f%% 超过阈值 %.3f%%" % (
                                name, width, height, label, ratio * 100, args.threshold * 100))
                            print("       ✗ 截图差异 %.3f%%（阈值 %.3f%%），差异图：%s" % (
                                ratio * 100, args.threshold * 100,
                                os.path.join(diff_root, shot_rel)))
                    ctx.close()
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=8)
        except Exception:  # noqa: BLE001
            server.kill()

    print("截图目录：%s" % shots_dir)
    if failures:
        print("视觉走查/截图回归失败 %d 项：" % len(failures))
        for item in failures:
            print("  - %s" % item)
        return 1
    print("视觉走查与截图回归通过（%d 个页面 × %d 个断点）" % (
        len(pages), len(breakpoints)))
    return 0


def main(argv=None) -> int:
    return _run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
