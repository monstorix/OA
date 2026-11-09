#!/usr/bin/env python3
"""列表页视觉探针（临时脚本）：截图 + 关键几何测量。

检查四件事：
  1. 全选复选框与行内复选框的中心 x 是否一致（表头对齐问题）
  2. 表格左缘与页面标题左缘是否一致（卡片内边距造成的错位）
  3. 列表页是否还残留 .table-card（外框卡片）
  4. 表头是否真的拿到了浅底色

用法：cd <仓库根> && python3 tools/ux_probe.py
截图写到仓库根目录 .screenshots/。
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

from tools._env import load_dotenv  # noqa: E402

load_dotenv(os.path.join(V2, ".env"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings")
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "1")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.sessions.backends.signed_cookies import SessionStore  # noqa: E402

from tools.target_user import admin_uid  # noqa: E402

UID = admin_uid()
PORT = int(os.environ.get("UI_PORT", "8881"))
BASE = "http://127.0.0.1:%d" % PORT
SHOTS = os.path.join(V2, ".screenshots")

PAGES = [
    ("docs", "/docs/"),
    ("recycle", "/docs/recycle/"),
    ("archive", "/docs/archive/"),
    ("picker", "/docform/"),
    ("scores", "/scores/"),
    ("search", "/search/?ssxs=shi&keyword=h"),
    ("templates", "/templates/"),
    ("templates-type", "/templates/type/rundown/"),
    ("templates-tokens", "/templates/tokens/"),
    ("templates-legacy", "/templates/legacy/"),
    ("templates-xlsx", "/templates/type/rundown/?fmt=xlsx"),
    ("templates-df", "/templates/type/docform/?fmt=xlsx"),
    ("tags", "/tags/"),
    ("users", "/users/"),
    ("site", "/site/"),
    ("roles", "/roles/"),
    ("roles-users", "/roles/?view=users"),
]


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


def measure(page, name: str) -> None:
    data = page.evaluate(
        """() => {
            const out = {};
            const table = document.querySelector('table.app-table');
            const card = document.querySelector('.table-card');
            out.hasTable = !!table;
            out.hasTableCard = !!card;

            const footer = document.querySelector('.app-footer');
            out.footerBottom = footer ? Math.round(footer.getBoundingClientRect().bottom) : null;
            out.footerTop = footer ? Math.round(footer.getBoundingClientRect().top) : null;
            out.bodyH = Math.round(document.body.getBoundingClientRect().height);
            var m = document.querySelector('main');
            out.mainH = m ? Math.round(m.getBoundingClientRect().height) : null;
            out.viewportH = window.innerHeight;
            out.docH = document.documentElement.scrollHeight;
            out.scrollY = Math.round(window.scrollY);
            var maxB = 0, who = '';
            document.querySelectorAll('body *').forEach(function (el) {
                var r = el.getBoundingClientRect();
                if (r.bottom > maxB) { maxB = r.bottom; who = el.tagName + '.' + String(el.className || '').slice(0, 28); }
            });
            out.deepest = Math.round(maxB);
            out.deepestWho = who;
            var dlg = document.querySelector('dialog.dialog');
            if (dlg) {
                out.dlgDisplay = getComputedStyle(dlg).display;
                out.dlgOpen = dlg.open;
                out.dlgH = Math.round(dlg.getBoundingClientRect().height);
            }

            if (!table) { return out; }
            out.tableLeft = table.getBoundingClientRect().left;
            const title = document.querySelector('.app-page-title');
            out.titleLeft = title ? title.getBoundingClientRect().left : null;
            const th = table.querySelector('thead th');
            out.theadBg = th ? getComputedStyle(th).backgroundColor : null;
            out.theadBorder = th ? getComputedStyle(th).borderBlockEndColor : null;
            const head = table.querySelector('thead .check');
            const row = table.querySelector('tbody .check');
            if (head) {
                const a = head.getBoundingClientRect();
                out.headCheck = {x: a.left + a.width / 2, y: a.top + a.height / 2, w: a.width};
            }
            if (row) {
                const b = row.getBoundingClientRect();
                out.rowCheck = {x: b.left + b.width / 2, y: b.top + b.height / 2, w: b.width};
            }
            const cell = table.querySelector('tbody .col-check');
            if (cell) {
                const c = cell.getBoundingClientRect();
                out.cellWidth = c.width;
            }
            const titleCell = table.querySelector('tbody .col-title');
            if (titleCell) {
                out.titleWidth = Math.round(titleCell.getBoundingClientRect().width);
            }
            return out;
        }"""
    )
    print("[%s]" % name)
    print("  table=%s table-card=%s" % (data.get("hasTable"), data.get("hasTableCard")))
    if data.get("titleLeft") is not None:
        print("  左缘: 表格 %.1f / 标题 %.1f" % (data["tableLeft"], data["titleLeft"]))
    print("  thead 底色=%s 下边框=%s" % (data.get("theadBg"), data.get("theadBorder")))
    if data.get("headCheck") and data.get("rowCheck"):
        dx = data["headCheck"]["x"] - data["rowCheck"]["x"]
        print("  复选框中心差: dx=%.2fpx（表头 %.1f / 行内 %.1f）"
              % (dx, data["headCheck"]["x"], data["rowCheck"]["x"]))
        print("  复选框列宽: %.1fpx（单元格宽 %.1fpx）"
              % (data["headCheck"]["w"], data.get("cellWidth") or 0))
    if data.get("titleWidth"):
        print("  标题列宽: %spx" % data["titleWidth"])
    if data.get("footerBottom") is not None:
        gap = (data["viewportH"] or 0) - data["footerBottom"]
        print("  页脚：底边 %spx / 视口 %spx（差 %spx）；页面高 %spx%s"
              % (data["footerBottom"], data["viewportH"], gap, data["docH"],
                 "（需滚动）" if (data["docH"] or 0) > (data["viewportH"] or 0) else "（一屏）"))
        print("        main %spx / body %spx / scrollY %s"
              % (data.get("mainH"), data.get("bodyH"), data.get("scrollY")))
        print("        deepest %s (%s)" % (data.get("deepest"), data.get("deepestWho")))
        if data.get("dlgDisplay"):
            print("        dialog: display=%s open=%s h=%s"
                  % (data.get("dlgDisplay"), data.get("dlgOpen"), data.get("dlgH")))


def main() -> int:
    from playwright.sync_api import sync_playwright

    from core.models import Doc, Rundown, RundownTpl

    pages = list(PAGES)
    rundown = Rundown.objects.order_by("-id").first()
    if rundown and rundown.rdate:
        pages.append(("rundown", "/rundown/?rd=%s" % rundown.rdate.strftime("%Y-%m-%d")))
        pages.append(("rundown-edit", "/rundown/%d/edit/" % rundown.id))
        pages.append(("rundown-print", "/rundown/%d/print/" % rundown.id))
    doc = Doc.objects.order_by("-id").first()
    if doc:
        pages.append(("docform-print", "/docform/print/?ids=%d" % doc.id))
        pages.append(("docs-edit", "/docs/%d/edit/" % doc.id))
    tpl = RundownTpl.objects.order_by("id").first()
    if tpl:
        pages.append(("templates-new-type", "/templates/?new_type=1"))

    os.makedirs(SHOTS, exist_ok=True)
    store = SessionStore()
    store["uid"] = UID
    store.save()

    # 注意：不能把 stdout 接成 PIPE 又不读——runserver 的访问日志会把管道缓冲区写满，
    # 然后服务端会阻塞在 write 上，表现为「第 N 个页面开始永远加载不完」。
    server = subprocess.Popen(
        [sys.executable, "manage.py", "runserver", str(PORT), "--noreload", "--verbosity", "0"],
        cwd=V2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        if not wait_server():
            print("dev server 未启动")
            return 1
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, path in pages:
                ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                ctx.add_cookies([{
                    "name": settings.SESSION_COOKIE_NAME, "value": store.session_key,
                    "domain": "127.0.0.1", "path": "/",
                }])
                page = ctx.new_page()
                page.goto(BASE + path, wait_until="load")
                page.wait_for_timeout(500)
                measure(page, label)
                page.screenshot(path=os.path.join(SHOTS, "list-%s-desktop.png" % label), full_page=True)

                mobile = browser.new_context(viewport={"width": 390, "height": 844})
                mobile.add_cookies([{
                    "name": settings.SESSION_COOKIE_NAME, "value": store.session_key,
                    "domain": "127.0.0.1", "path": "/",
                }])
                mp = mobile.new_page()
                mp.set_default_navigation_timeout(60000)
                mp.goto(BASE + path, wait_until="load")
                mp.wait_for_timeout(400)
                overflow = mp.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
                print("  390px 页面横向溢出: %spx" % overflow)
                mp.screenshot(path=os.path.join(SHOTS, "list-%s-mobile.png" % label), full_page=True)
                mobile.close()
                ctx.close()
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=8)
        except Exception:  # noqa: BLE001
            server.kill()
    print("截图目录：%s" % SHOTS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
