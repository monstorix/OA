#!/usr/bin/env python3
"""界面接线检查（真实浏览器）：编辑页全部主要交互 + 主要页面无 JS 异常。

为什么需要它：`regress.py` 检查的是「服务端渲染 + HTTP 行为」，看不到 JS 与 DOM 的接线。
历史上两处失效都是这个原因——
  · 平台切换更新 `.plat-opt` 的选中态，而模板里是 `.doc-plat-opt` → 点了不变色；
  · 记者搜索过滤 `#repListBox .rep-row`，而模板里是 `.doc-rep-row` → 过滤完全不生效。
`tests/test_form_wiring.py` 能抓「模板里根本没有这个类」，但抓不住「类在、行为断」，
所以两者互补；本脚本补的是**行为级**证据。

覆盖：
  1. 标准/新媒切换（选中态 + 隐藏域同步 + 打印文案随类型变化）
  2. 记者搜索过滤与恢复
  3. 标签候选过滤、点选加入、移除、隐藏域 tagid 同步
  4. 修改记录浮层开合（Esc 关闭）
  5. 打印（拦截 window.open 校验排版内容）、下载 docx（校验请求发出）
  6. 移动端（390px）侧栏抽屉开合
  7. 主要页面逐个打开，断言无未捕获 JS 异常

用法：
    cd <仓库根> && python3 tools/ui_check.py
    cd <仓库根> && UI_PORT=8899 python3 tools/ui_check.py

依赖：playwright（pip install playwright && playwright install chromium）。
缺依赖时打印提示并以 0 退出（不阻塞本地开发）。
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
# playwright 的 sync API 会在本线程挂一个事件循环，Django 据此判定为「异步上下文」
# 而拒绝同步 ORM 调用。本脚本的数据库访问都是阻塞式夹具（造/查/清），不是真异步任务。
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "1")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.sessions.backends.signed_cookies import SessionStore  # noqa: E402

from core.models import Doc, DocRevision, Rundown  # noqa: E402
from tools.target_user import admin_uid  # noqa: E402

UID = admin_uid()
PORT = int(os.environ.get("UI_PORT", "8877"))
BASE = "http://127.0.0.1:%d" % PORT
FAILS: list[str] = []
SKIPS: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print("  %s %-32s %s" % ("✓" if condition else "✗", label, detail))
    if not condition:
        FAILS.append(label)


def skip(label: str, why: str) -> None:
    print("  - %-32s %s" % (label, why))
    SKIPS.append(label)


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


def check_doc_type(page) -> None:
    labels = page.locator('.btn-group[aria-label="稿件平台"] label')
    if labels.count() != 2:
        check("平台按钮存在 2 个", False, "实际 %d" % labels.count())
        return

    def states():
        radios = page.locator('input[name="doctype"]')
        checked = [radios.nth(0).is_checked(), radios.nth(1).is_checked()]
        return checked, page.locator("#docTypeVal").input_value()

    labels.nth(1).click()
    page.wait_for_timeout(180)
    sel, hidden = states()
    check("点「新媒」后选中态切换", sel == [False, True], "选中=%s" % sel)
    check("隐藏域 docTypeVal 同步为 1", hidden == "1", "值=%s" % hidden)

    labels.nth(0).click()
    page.wait_for_timeout(180)
    sel, hidden = states()
    check("点回「标准」后恢复", sel == [True, False] and hidden == "0", "选中=%s 值=%s" % (sel, hidden))


def check_reporter_filter(page) -> None:
    rows = page.locator("#repListBox .doc-rep-row")
    total = rows.count()
    if total < 2:
        skip("记者搜索过滤", "记者不足 2 行")
        return

    def visible_count():
        return sum(1 for i in range(total) if rows.nth(i).evaluate('el => el.style.display !== "none"'))

    keyword = (rows.nth(0).get_attribute("data-name") or "a")[:1]
    page.evaluate("""(kw) => {
        const el = document.getElementById('repSearch');
        el.value = kw;
        el.dispatchEvent(new Event('input', { bubbles: true }));
    }""", keyword)
    page.wait_for_timeout(180)
    kept = visible_count()
    check("记者搜索「%s」过滤生效" % keyword, 0 < kept < total, "可见 %d/%d" % (kept, total))

    page.evaluate("""() => {
        const el = document.getElementById('repSearch');
        el.value = '';
        el.dispatchEvent(new Event('input', { bubbles: true }));
    }""")
    page.wait_for_timeout(180)
    check("清空搜索后恢复", visible_count() == total, "可见 %d/%d" % (visible_count(), total))


def check_tags(page) -> None:
    cands = page.locator("#tagList .tag-cand")
    if cands.count() < 1:
        skip("标签点选", "无候选标签")
        return

    def sel_count() -> int:
        return page.locator("#tagSelBox input[name='tagid']").count()

    before = sel_count()
    first_name = cands.nth(0).inner_text().strip()
    cands.nth(0).click()
    page.wait_for_timeout(180)
    after_add = sel_count()
    check("点选标签后隐藏域 +1", after_add == before + 1, "%d → %d（%s）" % (before, after_add, first_name))

    # 新加入的 chip 是 #tagSelBox 里最后一个带删除按钮的
    chips = page.locator("#tagSelBox .badge")
    removed = chips.nth(chips.count() - 1).locator("button.chip-x, button[class*=chip-x]")
    if removed.count():
        removed.first.click()
        page.wait_for_timeout(180)
        check("移除标签后隐藏域 -1", sel_count() == before, "%d → %d" % (after_add, sel_count()))
    else:
        check("选中 chip 含移除按钮", False, "未找到 button.chip-x")

    # 候选过滤：输入不存在的关键字应清空候选
    page.evaluate("""() => {
        const el = document.getElementById('tagSearch');
        el.value = '__no_such_tag__';
        el.dispatchEvent(new Event('input', { bubbles: true }));
    }""")
    page.wait_for_timeout(150)
    check("标签搜索可过滤候选", page.locator("#tagList .tag-cand").count() == 0,
          "剩余 %d 个" % page.locator("#tagList .tag-cand").count())

    page.evaluate("""() => {
        const el = document.getElementById('tagSearch');
        el.value = '';
        el.dispatchEvent(new Event('input', { bubbles: true }));
    }""")
    page.wait_for_timeout(150)
    check("清空标签搜索后候选恢复", page.locator("#tagList .tag-cand").count() >= 1,
          "剩余 %d 个" % page.locator("#tagList .tag-cand").count())


def check_rev_panel(page) -> None:
    modal = page.locator("#revModal")
    if not modal.count():
        skip("修改记录浮层", "该稿件无修订记录面板")
        return
    page.evaluate("toggleRevPanel()")
    page.wait_for_timeout(150)
    opened = modal.evaluate("el => el.open")
    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    closed = not modal.evaluate("el => el.open")
    check("修改记录浮层可开可关", opened and closed, "开=%s 关=%s" % (opened, closed))


def check_edit_lock_banner(page, doc_id: int) -> None:
    """他人活跃编辑时编辑页出现横幅；对方释放后，心跳把它撤掉。

    横幅是「两个人同时在改同一稿件」的唯一可见提示，服务端只渲染一份静态 HTML，
    后续增删都靠 `docs_collab.js` 的心跳——只有真浏览器能验证这一段。
    """
    if not doc_id:
        skip("编辑锁横幅", "无稿件")
        return
    from datetime import datetime as _dt

    from django.db import connection

    def set_other_lock(active: bool) -> None:
        with connection.cursor() as cur:
            cur.execute("DELETE FROM doc_edit_locks WHERE doc_id=%s AND user_id=3", [doc_id])
            if active:
                cur.execute(
                    "INSERT INTO doc_edit_locks (doc_id,user_id,user_name,hb_time) VALUES (%s,3,%s,%s)",
                    [doc_id, "__ui_check__", _dt.now()],
                )

    set_other_lock(True)
    try:
        page.goto(BASE + "/docs/%d/edit/" % doc_id, wait_until="load")
        page.wait_for_timeout(700)
        banner = page.locator("#editLockBanner")
        shown = banner.count() == 1 and "__ui_check__" in (banner.inner_text() or "")
        check("他人编辑时出现锁横幅", shown, (banner.inner_text() if banner.count() else "无横幅"))

        # 对方释放后，下一次心跳应当把横幅撒掉（不等 30 秒，直接触发一次心跳）
        set_other_lock(False)
        page.evaluate("() => { if (window.docCollabTick) { window.docCollabTick(); } }")
        page.wait_for_timeout(700)
        check("对方释放后横幅消失", page.locator("#editLockBanner").count() == 0,
              "剩余横幅 %d" % page.locator("#editLockBanner").count())
    finally:
        set_other_lock(False)


def check_list_layout(page) -> None:
    """列表页版式契约：无外框卡片、全选与行内复选框对齐、表头/表格同左缘。

    这三条是列表页最容易回退的地方（外加表头背景），所以放在浏览器层锁住：
    服务端回归看不到几何，模板里换个 class 就能默默回退。
    """
    page.goto(BASE + "/docs/", wait_until="load")
    page.wait_for_timeout(400)

    metrics = page.evaluate(
        """() => {
            const table = document.querySelector('table.app-table');
            if (!table) { return null; }
            const head = table.querySelector('thead .check');
            const row = table.querySelector('tbody .check');
            const title = document.querySelector('.app-page-title');
            const th = table.querySelector('thead th');
            const a = head ? head.getBoundingClientRect() : null;
            const b = row ? row.getBoundingClientRect() : null;
            return {
                tableCard: document.querySelectorAll('.table-card').length,
                tableLeft: table.getBoundingClientRect().left,
                titleLeft: title ? title.getBoundingClientRect().left : null,
                headX: a ? a.left + a.width / 2 : null,
                rowX: b ? b.left + b.width / 2 : null,
                theadBg: th ? getComputedStyle(th).backgroundColor : null,
            };
        }"""
    )
    if not metrics:
        skip("列表页版式", "稿件库当前无数据")
        return
    check("列表不再套 .table-card 外框", metrics["tableCard"] == 0,
          "命中 %d 个" % metrics["tableCard"])
    if metrics["headX"] is not None and metrics["rowX"] is not None:
        delta = abs(metrics["headX"] - metrics["rowX"])
        check("全选与行内复选框对齐", delta < 0.5, "偏差 %.2fpx" % delta)
    if metrics["titleLeft"] is not None:
        delta = abs(metrics["tableLeft"] - metrics["titleLeft"])
        check("表格与页面标题同左缘", delta < 1, "偏差 %.1fpx" % delta)
    check("表头有浅底色", metrics["theadBg"] not in (None, "rgba(0, 0, 0, 0)"),
          metrics["theadBg"] or "无")


def check_help_dialog(page, path: str, dialog_id: str, label: str) -> None:
    """帮助入口：图标按钮能拆开弹层、能关闭（帮助文字不再常驻界面）。"""
    page.goto(BASE + path, wait_until="load")
    page.wait_for_timeout(300)
    trigger = page.locator('[data-bs-target="#%s"]' % dialog_id)
    if trigger.count() == 0:
        skip("帮助弹层（%s）" % label, "页面无帮助入口")
        return
    trigger.first.click()
    page.wait_for_timeout(350)
    opened = page.evaluate(
        "(id) => { const d = document.getElementById(id); return !!d && d.open; }", dialog_id
    )
    check("%s 帮助弹层可打开" % label, opened, "open=%s" % opened)
    # 关闭走弹层内的按钮（BS6 的 Esc 依赖焦点在 dialog 内，不在这里断言）
    page.click('#%s .dialog-footer [data-bs-dismiss="dialog"]' % dialog_id)
    page.wait_for_timeout(700)
    closed = page.evaluate(
        "(id) => { const d = document.getElementById(id); return !!d && !d.open; }", dialog_id
    )
    check("%s 帮助弹层可关闭" % label, closed, "closed=%s" % closed)


def check_print_toolbar(page, path: str, label: str) -> None:
    """打印页工具条：动作必须排在**一行**。

    这里踩过真坑：`<select class="form-control">` 自带 `width:100%`，在 flex 动作区里
    会把容器的 max-content 算成 min-content，导致最后一个按钮挤到第二行。
    """
    page.goto(BASE + path, wait_until="load")
    page.wait_for_timeout(300)
    metrics = page.evaluate(
        """() => {
            const box = document.querySelector('.app-page-actions');
            if (!box) { return null; }
            const tops = [...box.children]
                .filter((el) => el.offsetParent !== null)
                .map((el) => Math.round(el.getBoundingClientRect().top));
            return { rows: new Set(tops).size, count: tops.length };
        }"""
    )
    if not metrics:
        skip("%s 工具条" % label, "无动作区")
        return
    check("%s 工具条动作单行" % label, metrics["rows"] == 1,
          "%d 行 / %d 个控件" % (metrics["rows"], metrics["count"]))


def check_site_grid(page) -> None:
    """站点设置：2×2 卡片对齐（同一行等高、同宽），且无横向溢出。"""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(BASE + "/site/", wait_until="load")
    page.wait_for_timeout(300)
    data = page.evaluate(
        """() => {
            const cards = [...document.querySelectorAll('main > .row > div > .card')];
            return {
                count: cards.length,
                boxes: cards.map(c => {
                    const r = c.getBoundingClientRect();
                    return {x: Math.round(r.x), y: Math.round(r.y),
                            w: Math.round(r.width), h: Math.round(r.height)};
                }),
                docW: document.documentElement.scrollWidth,
                inner: window.innerWidth,
            };
        }"""
    )
    boxes = data["boxes"]
    if len(boxes) < 4:
        skip("站点设置：卡片布局", "只找到 %d 张卡片" % len(boxes))
        return
    row1 = abs(boxes[0]["y"] - boxes[1]["y"]) <= 1 and abs(boxes[0]["w"] - boxes[1]["w"]) <= 1
    row2 = abs(boxes[2]["y"] - boxes[3]["y"]) <= 1 and abs(boxes[2]["w"] - boxes[3]["w"]) <= 1
    check("站点设置：卡片两列对齐", row1 and row2,
          "y/w=%s" % [(b["y"], b["w"]) for b in boxes])
    check("站点设置：1440px 无横向溢出", data["docW"] <= data["inner"] + 1,
          "文档 %s / 视口 %s" % (data["docW"], data["inner"]))

    page.set_viewport_size({"width": 390, "height": 900})
    page.goto(BASE + "/site/", wait_until="load")
    page.wait_for_timeout(250)
    narrow = page.evaluate(
        "() => ({docW: document.documentElement.scrollWidth, inner: window.innerWidth})"
    )
    check("站点设置：390px 无横向溢出", narrow["docW"] <= narrow["inner"] + 1,
          "文档 %s / 视口 %s" % (narrow["docW"], narrow["inner"]))
    page.set_viewport_size({"width": 1440, "height": 900})


def check_theme_switch(page) -> None:
    """主题：我的资料里切换配色立即生效，并能恢复成“跟随站点”。"""
    page.goto(BASE + "/myinfo/", wait_until="load")
    page.wait_for_timeout(300)
    before = page.evaluate("() => document.documentElement.dataset.theme")
    if page.locator("#themeCard input[value='ink']").count() == 0:
        skip("主题：个人切换", "我的资料没有配色卡片")
        return

    page.check("#themeCard input[value='ink']")
    page.click("#themeCard button[type=submit]")
    page.wait_for_load_state("load")
    page.wait_for_timeout(300)
    after = page.evaluate("() => document.documentElement.dataset.theme")
    check("主题：个人切换生效", after == "ink", "%s → %s" % (before, after))

    page.check("#themeCard input[value='']")
    page.click("#themeCard button[type=submit]")
    page.wait_for_load_state("load")
    page.wait_for_timeout(300)
    back = page.evaluate("() => document.documentElement.dataset.theme")
    check("主题：恢复跟随站点", back == before, "%s（预期 %s）" % (back, before))


def check_alert_spacing(page) -> None:
    """提示条（alert）与下方内容之间要有边距，不能贴在一起。"""
    page.goto(BASE + "/docs/?denied=area", wait_until="load")
    page.wait_for_timeout(300)
    data = page.evaluate(
        """() => {
            const a = document.querySelector('main .alert');
            if (!a) { return {found: false}; }
            return {found: true, mb: parseFloat(getComputedStyle(a).marginBottom)};
        }"""
    )
    if not data.get("found"):
        skip("提示条间距", "页面没有 alert")
        return
    check("提示条与下方内容有间距", data["mb"] >= 8, "margin-bottom=%spx" % data["mb"])


def check_time_column(page) -> None:
    """稿件库：播出/提交同列常驻（md+），不因宽度被藏起来。"""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(BASE + "/docs/", wait_until="load")
    page.wait_for_timeout(300)
    data = page.evaluate(
        """() => {
            const th = [...document.querySelectorAll('table.app-table thead th')]
                .find(h => h.textContent.includes('播出'));
            const cell = document.querySelector('table.app-table tbody td .app-time-line');
            const visible = el => {
                if (!el) { return false; }
                const r = el.getBoundingClientRect();
                return r.width > 0 && getComputedStyle(el).display !== 'none';
            };
            return {
                hasHeader: !!th && visible(th),
                hasCell: visible(cell),
                headerText: th ? th.textContent.trim() : '',
            };
        }"""
    )
    check("稿件库：时间列常驻可见", data["hasHeader"] and data["hasCell"],
          "表头=%r" % data.get("headerText"))


def check_archive_toggle(page) -> None:
    """存储池：记者总览与多选合并；口径切换是服务端渲染，只剩一个选择面。"""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(BASE + "/docs/archive/", wait_until="load")
    page.wait_for_timeout(300)

    before = page.evaluate(
        """() => {
            const form = document.getElementById('archiveForm');
            const date = document.getElementById('blockDate');
            return {
                form: !!form, date: !!date,
                boxes: document.querySelectorAll('.arc-cb').length,
                apply: document.querySelectorAll("form[action='/docs/archive/apply/']").length,
            };
        }"""
    )
    check("存储池：默认显示记者多选", before["form"] and not before["date"], str(before))
    check("存储池：提交表单指向 apply 端点", before["apply"] >= 1,
          "找到 %d 个" % before["apply"])

    if before["boxes"]:
        page.check(".arc-cb")
        page.wait_for_timeout(150)
        picked = page.evaluate(
            """() => ({
                count: (document.getElementById('arcCount') || {}).textContent || '',
                sum: (document.getElementById('arcSum') || {}).textContent || '',
                enabled: (!document.getElementById('arcArchive').disabled ||
                          !document.getElementById('arcRestore').disabled),
                confirm: document.getElementById('arcArchive').getAttribute('data-confirm') || '',
            })"""
        )
        check("存储池：勾选后实时汇总人数与篇数",
              "已选 1 位记者" in picked["count"] and picked["enabled"], str(picked))
        check("存储池：确认文案跟随选择", "1 位记者" in picked["confirm"],
              picked["confirm"][:48])
    else:
        skip("存储池：勾选后实时汇总人数与篇数", "库里没有带稿件的记者")

    # btn-check 的 input 被 label 盖住，点 label（native label 会转发给 input 并提交 GET）
    page.click("section.app-list .app-list-actions label:has(input[value='date'])")
    page.wait_for_load_state("load")
    page.wait_for_timeout(300)
    after = page.evaluate(
        """() => ({
            form: !!document.getElementById('archiveForm'),
            date: !!document.getElementById('blockDate'),
            hint: document.body.textContent.includes('查询命中'),
        })"""
    )
    check("存储池：切到按日期生效", after["date"] and not after["form"] and after["hint"],
          str(after))


def check_footer(page) -> None:
    """页脚：贴住视口底部（页面短时不留空白），“回到顶部”可用。"""
    page.goto(BASE + "/users/", wait_until="load")
    page.wait_for_timeout(300)
    data = page.evaluate(
        """() => {
            const f = document.querySelector('.app-footer');
            return {
                has: !!f,
                bottom: f ? Math.round(f.getBoundingClientRect().bottom) : null,
                vh: window.innerHeight,
            };
        }"""
    )
    if not data.get("has"):
        skip("页脚", "页面无页脚")
        return
    check("页脚贴住视口底部", abs(data["bottom"] - data["vh"]) <= 1,
          "底边 %s / 视口 %s" % (data["bottom"], data["vh"]))

    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    page.wait_for_timeout(250)
    page.click("[data-scroll-top]")
    page.wait_for_timeout(800)
    top = page.evaluate("() => Math.round(window.scrollY)")
    check("页脚「回到顶部」生效", top == 0, "scrollY=%s" % top)


def check_conflict_flow(page) -> None:
    """他人先保存 → 冲突对照页（差异已渲染）→ 覆盖保存。

    服务端回归能看到「返回了冲突页」，但看不到差异对照是否真的算出来、
    覆盖按钮提交后是否回到列表并成功落库——这两步只有浏览器能证明。
    """
    from datetime import datetime as _dt

    from django.db import connection

    title = "__ui_check_conflict__"

    def cleanup() -> None:
        # 覆盖保存后标题会变成“…我的”，必须用前缀匹配，否则清不干净（曾因此残留测试稿）
        ids = list(Doc.objects.filter(DocTitle__startswith=title).values_list("id", flat=True))
        if not ids:
            return
        marks = ",".join(["%s"] * len(ids))
        with connection.cursor() as cur:
            for table in ("doc_tags", "doc_reporters", "doc_revisions", "doc_edit_locks"):
                try:
                    cur.execute("DELETE FROM %s WHERE doc_id IN (%s)" % (table, marks), ids)
                except Exception:  # noqa: BLE001
                    pass
            cur.execute("DELETE FROM doc WHERE id IN (%s)" % marks, ids)

    cleanup()
    doc = Doc.objects.create(
        DocTitle=title, DocContent="<p>初始正文</p>",
        Reporter=UID, type=0, status=0, ver=1, DocData=_dt.now(),
    )
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    try:
        page.goto(BASE + "/docs/%d/edit/" % doc.id, wait_until="load")
        page.wait_for_selector("#editor-container .w-e-text-container", timeout=20000)

        # 模拟「他人先保存」：把版本推到 2，页面里的 baseVer 仍是 1
        Doc.objects.filter(pk=doc.id).update(ver=2, DocContent="<p>他人的正文</p>")
        page.evaluate("document.getElementById('DocTitle').value = '__ui_check_conflict__我的'")
        page.click('button[type="submit"][form="docForm"]')
        try:
            page.wait_for_selector("text=保存冲突", timeout=20000)
        except Exception:  # noqa: BLE001
            pass

        on_conflict = page.locator("#confDiff").count() == 1
        diff = page.locator("#confDiff").inner_text() if on_conflict else ""
        check("过期保存进入冲突页", on_conflict and "保存冲突" in page.inner_text("body"),
              page.url)
        check("差异对照已渲染", bool(diff.strip()) and "正在生成差异对照" not in diff,
              (diff.strip()[:40] or "空"))

        page.click('#confForm button[type="submit"]')
        try:
            page.wait_for_url(lambda url: url.path.rstrip("/").endswith("/docs"), timeout=20000)
        except Exception:  # noqa: BLE001
            pass
        doc.refresh_from_db()
        check("覆盖保存生效并回到列表", page.url.rstrip("/").endswith("/docs") and int(doc.ver) == 3,
              "url=%s ver=%s" % (page.url, doc.ver))
        check("冲突流程无 JS 异常", not errors, "; ".join(errors[:2]))
    finally:
        cleanup()


def check_print_and_download(page) -> None:
    has_editor = page.locator(".w-e-text-container").count() > 0
    if not has_editor:
        skip("打印输出", "编辑器未加载")
    else:
        page.evaluate("""() => {
            window.__sink = [];
            window.open = function () {
                const buf = [];
                window.__sink.push(buf);
                return {
                    document: { open(){}, close(){}, write(s){ buf.push(String(s)); } },
                    focus(){}, print(){ window.__printed = (window.__printed || 0) + 1; },
                    close(){},
                };
            };
        }""")
        page.evaluate("document.getElementById('DocTitle').value = '__ui_check_title__'")
        page.evaluate("document.getElementById('docTypeVal').value = '1'")
        page.evaluate("printDoc()")
        page.wait_for_timeout(300)
        joined = page.evaluate("(window.__sink || []).map(b => b.join('')).join('')")
        check("打印窗口收到稿件标题", "__ui_check_title__" in (joined or ""), "长度 %d" % len(joined or ""))
        check("打印文案跟随稿件类型", "新媒稿件" in (joined or ""),
              "含新媒稿件=%s" % ("新媒稿件" in (joined or "")))

    requests: list[str] = []
    page.on("request", lambda req: requests.append(req.url))
    clicked = page.evaluate("""() => {
        if (typeof downDocx !== 'function') { return false; }
        downDocx();
        return true;
    }""")
    if not clicked:
        skip("下载 docx 请求", "未找到 downDocx()")
    else:
        page.wait_for_timeout(700)
        hit = [u for u in requests if "/docs/export/docx/" in u]
        check("下载按钮发出 docx 导出请求", bool(hit), hit[0].split("?")[0] if hit else "无请求")


def check_desktop_panel(page) -> None:
    """≥768px：响应式 drawer 应自动回到静态栏，悬浮按钮隐藏。"""
    fab_visible = page.locator("#panelToggle").is_visible()
    side = page.locator("#docSideCol")
    pos = side.evaluate("el => getComputedStyle(el).position")
    width = side.evaluate("el => el.getBoundingClientRect().width")
    check("桌面端悬浮按钮隐藏", not fab_visible, "可见=%s" % fab_visible)
    check("桌面端侧栏为静态栏", pos == "static" and width > 0, "%s / %.0fpx" % (pos, width))


def check_mobile_panel(context) -> None:
    page = context.new_page()
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(BASE + "/docs/new/", wait_until="load")
    page.wait_for_timeout(500)
    fab = page.locator("#panelToggle")
    side = page.locator("#docSideCol")
    if not fab.is_visible():
        check("移动端侧栏按钮可见", False, "390px 下仍不可见")
    else:
        check("移动端侧栏初始收起", not side.evaluate("el => el.open"))
        fab.click()
        page.wait_for_timeout(400)
        opened = side.evaluate("el => el.open")
        modal = side.evaluate("el => { try { return el.matches(':modal'); } catch (e) { return null; } }")
        check("BS6 原生 drawer 打开", opened, "open=%s 原生模态=%s" % (opened, modal))
        rect = side.evaluate("el => { const r = el.getBoundingClientRect();"
                             " return {w: r.width, right: r.right, h: r.height}; }")
        vw = page.evaluate("innerWidth")
        vh = page.evaluate("innerHeight")
        check("抽屉贴边且不超出视口",
              abs(rect["right"] - vw) <= 1 and rect["w"] >= vw - 1 and rect["h"] <= vh + 1,
              "%.0fx%.0f，右缘 %.0f/%.0f" % (rect["w"], rect["h"], rect["right"], vw))
        page.locator("#docSideCol .btn-close").click()
        page.wait_for_timeout(400)
        check("关闭按钮收起抽屉", not side.evaluate("el => el.open"))

        fab.click()
        page.wait_for_timeout(400)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        check("Esc 收起抽屉", not side.evaluate("el => el.open"))
    page.close()


def check_pages_no_js_error(page, doc_id: int, rundown_id: int) -> None:
    paths = ["/docs/", "/search/?kw=a", "/scores/", "/tags/", "/tags/attach/",
             "/tags/maint/", "/docform/", "/rundown/", "/templates/", "/users/",
             "/migrate/", "/myinfo/", "/docs/recycle/", "/docs/archive/"]
    if doc_id:
        paths.append("/docs/%d/edit/" % doc_id)
    if rundown_id:
        paths += ["/rundown/%d/edit/" % rundown_id]

    current = {"path": ""}
    collected: dict[str, list[str]] = {}

    def on_error(exc):
        collected.setdefault(current["path"], []).append(str(exc))

    page.on("pageerror", on_error)
    bad = []
    for path in paths:
        current["path"] = path
        # 模板语法错误会渲染成 500，且往往不产生 JS 异常——必须断言状态码
        resp = page.goto(BASE + path, wait_until="load")
        page.wait_for_timeout(400)
        if resp is not None and resp.status >= 400:
            bad.append("%s → HTTP %d" % (path, resp.status))
    bad += ["%s → %s" % (p, errs[0][:60]) for p, errs in collected.items()]
    check("主要页面无 4xx/5xx 与 JS 异常", not bad, "%d 个页面异常" % len(bad) if bad else "%d 页" % len(paths))
    for item in bad:
        print("      · %s" % item)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("未安装 playwright，跳过浏览器检查（pip install playwright && playwright install chromium）")
        return 0

    store = SessionStore()
    store["uid"] = UID
    store.save()

    # 修订浮层仅在存在修订记录时渲染：没有就临时造一条，finally 里删掉。
    # 必须排除本脚本自己的夹具：冲突用例会在中途把那些稿件清掉，提前取它们的 id 会 404。
    doc_id = (
        Doc.objects.exclude(DocTitle__startswith="__ui_check_conflict__")
        .order_by("-id")
        .values_list("id", flat=True)
        .first()
        or 0
    )
    rundown_id = Rundown.objects.order_by("-id").values_list("id", flat=True).first() or 0
    rev_made = False
    if doc_id and not DocRevision.objects.filter(doc_id=doc_id).exists():
        from django.utils import timezone

        DocRevision.objects.create(
            doc_id=doc_id, ver=999, editor_id=UID, editor_name="__ui_check__",
            edit_time=timezone.now(), diff_html="I\x1fUI 检查新增行", content="",
        )
        rev_made = True

    # 不能接 PIPE 又不读：runserver 的访问日志会写满管道缓冲区并阻塞服务端，
    # 表现为「跑到某一步页面就再也不返回」。
    server = subprocess.Popen(
        [sys.executable, "manage.py", "runserver", str(PORT), "--noreload", "--verbosity", "0"],
        cwd=V2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
            page.wait_for_timeout(700)

            print("— 编辑页：平台 / 记者 / 标签 / 修订 / 打印导出 —")
            check_desktop_panel(page)
            check_doc_type(page)
            check_reporter_filter(page)
            check_tags(page)
            check_print_and_download(page)
            check("编辑页无 JS 异常", not js_errors, "; ".join(js_errors[:2]))

            if doc_id:
                print("\n— 已有稿件：修订记录浮层 —")
                page.goto(BASE + "/docs/%d/edit/" % doc_id, wait_until="load")
                page.wait_for_timeout(600)
                check_rev_panel(page)

                print("\n— 已有稿件：他人编辑锁 —")
                check_edit_lock_banner(page, doc_id)

            print("\n— 列表页版式 —")
            check_list_layout(page)

            print("\n— 帮助入口 —")
            check_help_dialog(page, "/docform/", "pickerHelp", "审播单")
            if rundown_id:
                check_help_dialog(page, "/rundown/%d/edit/" % rundown_id, "rdEditHelp", "串联单编排")
            check_help_dialog(page, "/templates/?doc=rundown&path=table", "tplHelp", "模板与栏目")
            check_help_dialog(page, "/migrate/", "migrateHelp", "迁移体检")

            print("\n— 页脚 —")
            check_footer(page)

            print("\n— 主题配色 —")
            check_theme_switch(page)

            print("\n— 列表时间列 / 提示条间距 —")
            check_time_column(page)
            check_alert_spacing(page)

            print("\n— 存储池分段切换 —")
            check_archive_toggle(page)

            print("\n— 站点设置布局 —")
            check_site_grid(page)

            print("\n— 打印页工具条 —")
            if rundown_id:
                check_print_toolbar(page, "/rundown/%d/print/" % rundown_id, "串联单打印")
            if doc_id:
                check_print_toolbar(page, "/docform/print/?ids=%d" % doc_id, "审播单打印")

            print("\n— 双账号：保存冲突与覆盖 —")
            check_conflict_flow(page)

            print("\n— 移动端（390px）—")
            check_mobile_panel(context)

            print("\n— 主要页面 JS 异常扫描 —")
            check_pages_no_js_error(page, doc_id, rundown_id)

            browser.close()
    finally:
        if rev_made:
            DocRevision.objects.filter(doc_id=doc_id, editor_name="__ui_check__").delete()
        server.terminate()
        try:
            server.wait(timeout=8)
        except Exception:  # noqa: BLE001
            server.kill()

    print()
    if SKIPS:
        print("跳过 %d 项：%s" % (len(SKIPS), "；".join(SKIPS)))
    if FAILS:
        print("失败 %d 项：%s" % (len(FAILS), "；".join(FAILS)))
        return 1
    print("浏览器接线检查全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
