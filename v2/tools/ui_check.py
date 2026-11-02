#!/usr/bin/env python3
"""界面接线检查（真实浏览器）：标准/新媒切换、记者搜索过滤、侧栏开合。

为什么需要它：`regress.py` 检查的是「服务端渲染 + HTTP 行为」，看不到 JS 与 DOM 的接线。
历史上两处失效都是这个原因——
  · 平台切换更新 `.plat-opt` 的选中态，而模板里是 `.doc-plat-opt` → 点了不变色；
  · 记者搜索过滤 `#repListBox .rep-row`，而模板里是 `.doc-rep-row` → 过滤完全不生效。
静态选择器审计（`tools/audit_wiring.py`）能抓「模板里根本没有这个类」，
但抓不住「类改了名但 JS 仍能跑」的行为差异，所以两者互补。

用法：
    cd v2 && python3 tools/ui_check.py             # 默认 8877 端口临时起服务
    cd v2 && UI_PORT=8899 python3 tools/ui_check.py

依赖：playwright（`pip install playwright && playwright install chromium`）。
缺依赖时打印提示并退出码 0（不阻塞本地开发）。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request

V2 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, V2)
os.chdir(V2)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.sessions.backends.signed_cookies import SessionStore  # noqa: E402

PORT = int(os.environ.get("UI_PORT", "8877"))
BASE = "http://127.0.0.1:%d" % PORT
FAILS: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print("  %s %-28s %s" % ("✓" if condition else "✗", label, detail))
    if not condition:
        FAILS.append(label)


def wait_server(timeout: float = 25.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(BASE + "/login/", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.4)
    return False


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("未安装 playwright，跳过浏览器检查（pip install playwright && playwright install chromium）")
        return 0

    store = SessionStore()
    store["uid"] = 1
    store.save()

    server = subprocess.Popen(
        [sys.executable, "manage.py", "runserver", str(PORT), "--noreload", "--verbosity", "0"],
        cwd=V2, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        if not wait_server():
            print("✗ dev server 未启动")
            return 1

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            context.add_cookies([{
                "name": settings.SESSION_COOKIE_NAME, "value": store.session_key,
                "domain": "127.0.0.1", "path": "/",
            }])
            page = context.new_page()
            js_errors: list[str] = []
            page.on("pageerror", lambda exc: js_errors.append(str(exc)))

            page.goto(BASE + "/docs/new/", wait_until="load")
            page.wait_for_timeout(600)

            # ---- 1) 标准/新媒 切换（视觉选中态 + 隐藏域） ----
            opts = page.locator(".doc-plat-opt")
            check("平台按钮存在 2 个", opts.count() == 2, "实际 %d" % opts.count())
            if opts.count() == 2:
                def states():
                    classes = [opts.nth(i).get_attribute("class") or "" for i in range(opts.count())]
                    return ["is-selected" in c for c in classes], page.locator("#docTypeVal").input_value()

                opts.nth(1).click()
                page.wait_for_timeout(200)
                sel, hidden = states()
                check("点「新媒」后选中态切换", sel == [False, True], "选中=%s" % sel)
                check("隐藏域 docTypeVal 同步为 1", hidden == "1", "值=%s" % hidden)

                opts.nth(0).click()
                page.wait_for_timeout(200)
                sel, hidden = states()
                check("点回「标准」后恢复", sel == [True, False] and hidden == "0", "选中=%s 值=%s" % (sel, hidden))

            # ---- 2) 记者搜索过滤 ----
            rows = page.locator("#repListBox .doc-rep-row")
            total = rows.count()
            check("记者行渲染", total >= 1, "%d 行" % total)
            if total >= 2:
                def visible_count():
                    return sum(1 for i in range(total)
                               if rows.nth(i).evaluate('el => el.style.display !== "none"'))

                keyword = (rows.nth(0).get_attribute("data-name") or "a")[:1]
                page.evaluate("""(kw) => {
                    const el = document.getElementById('repSearch');
                    el.value = kw;
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                }""", keyword)
                page.wait_for_timeout(200)
                kept = visible_count()
                check("搜索「%s」后过滤生效" % keyword, 0 < kept < total, "可见 %d/%d" % (kept, total))

                page.evaluate("""() => {
                    const el = document.getElementById('repSearch');
                    el.value = '';
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                }""")
                page.wait_for_timeout(200)
                check("清空搜索后恢复", visible_count() == total, "可见 %d/%d" % (visible_count(), total))

            # ---- 3) 侧栏开合（桌面端 FAB 隐藏时跳过，不算失败） ----
            fab = page.locator("#panelToggle")
            if fab.count() and fab.is_visible():
                before = page.locator("#docSideCol").get_attribute("class") or ""
                fab.click()
                page.wait_for_timeout(250)
                after = page.locator("#docSideCol").get_attribute("class") or ""
                check("侧栏开合改变 is-active", ("is-active" in before) != ("is-active" in after),
                      "%s → %s" % (before.strip()[-24:], after.strip()[-24:]))
            else:
                print("  - 侧栏按钮在桌面端不可见（该断点下侧栏常驻，跳过）")

            check("页面无 JS 报错", not js_errors, "; ".join(js_errors[:2]))
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=8)
        except Exception:  # noqa: BLE001
            server.kill()

    print()
    if FAILS:
        print("失败 %d 项：%s" % (len(FAILS), "；".join(FAILS)))
        return 1
    print("浏览器接线检查全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
