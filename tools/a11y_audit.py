#!/usr/bin/env python3
"""颜色/对比度与图标按钮审计（真实浏览器计算样式）。

为什么需要它：设计系统里写的「*-600 + 白字」是否真的达标，只能看浏览器算出来的
颜色。本脚本把页面上可见的按钮/徽标/页签逐个取前景色与**合成后的实际底色**，
换算 WCAG 对比度；同时检查「纯图标按钮」有没有 aria-label/title。

用法：
    cd <仓库根> && python3 tools/a11y_audit.py           # 全量
    cd <仓库根> && python3 tools/a11y_audit.py --min 4.5 # 只看不达标的
    cd <仓库根> && python3 tools/a11y_audit.py --dark   # 暗色模式（跟随系统偏好）
    cd <仓库根> && python3 tools/a11y_audit.py --dark   # 暗色模式（跟随系统偏好）

退出码：0 = 全部达标；1 = 有未达标项（CI 用）。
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

from core.auth import populate_session  # noqa: E402
from core.models import Doc, OAUser, Rundown  # noqa: E402
from tools.target_user import admin_uid  # noqa: E402

UID = admin_uid()
PORT = int(os.environ.get("A11Y_PORT", "8891"))
BASE = "http://127.0.0.1:%d" % PORT

# 需要审计的页面（登录后可达的主要界面）
PAGES = [
    ("稿件库", "/docs/"),
    ("回收站", "/docs/recycle/"),
    ("存储池", "/docs/archive/"),
    ("检索", "/search/?ssxs=shi"),
    ("计分", "/scores/"),
    ("标签", "/tags/"),
    ("节目单", "/rundown/"),
    ("输出模板", "/templates/"),
    ("输出方案", "/templates/type/rundown/"),
    ("默认版式", "/templates/bindings/"),
    ("令牌手册", "/templates/tokens/"),
    ("栏目管理", "/columns/"),
    ("用户", "/users/"),
    ("站点设置", "/site/"),
    ("权限设置", "/roles/"),
    ("管理概览", "/manage/"),
    ("编发指引", "/publish/"),
    ("编发主题", "/publish/styles/"),
    ("开放 API", "/api/"),
    ("我的资料", "/myinfo/"),
]

# 需要审计的选择器（页面上可见的交互/状态元素）
AUDIT_JS = r"""() => {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });

  function toRgba(str) {
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = 'rgba(0,0,0,0)';
    ctx.fillStyle = str;
    ctx.fillRect(0, 0, 1, 1);
    const d = ctx.getImageData(0, 0, 1, 1).data;
    return [d[0], d[1], d[2], d[3] / 255];
  }

  function effectiveBg(el) {
    const layers = [];
    let node = el;
    while (node && node.nodeType === 1) {
      const cs = getComputedStyle(node);
      const c = toRgba(cs.backgroundColor);
      if (c[3] > 0.001) {
        layers.push(c);
        if (c[3] >= 0.999) { break; }
      }
      // 渐变背景：backgroundColor 是透明的，真正上色的是 background-image。
      // 取第一个色标作为近似值（我们的主栏就是三层天蓝渐变，两端亮度接近）。
      const img = cs.backgroundImage;
      if (img && img !== 'none') {
        const m = img.match(/rgba?\([^)]+\)|oklch\([^)]+\)|#[0-9a-f]{3,8}/i);
        if (m) {
          const g = toRgba(m[0]);
          layers.push(g);
          if (g[3] >= 0.999) { break; }
        }
      }
      node = node.parentElement;
    }
    let base = [255, 255, 255];
    for (let i = layers.length - 1; i >= 0; i -= 1) {
      const l = layers[i];
      base = [0, 1, 2].map((k) => l[k] * l[3] + base[k] * (1 - l[3]));
    }
    return base;
  }

  const lum = (c) => {
    const f = (v) => { const x = v / 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
  };
  const ratio = (a, b) => {
    const l1 = lum(a), l2 = lum(b);
    const hi = Math.max(l1, l2), lo = Math.min(l1, l2);
    return (hi + 0.05) / (lo + 0.05);
  };

  const hex = (c) => '#' + c.slice(0, 3).map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');

  const SELECTORS = [
    '.app-navbar .navbar-brand', '.app-navbar .nav-link', '.app-navbar .btn-icon',
    '.app-subnav .nav-link.active', '.app-subnav .nav-link:not(.active)',
    '.btn-solid', '.btn-outline', '.btn-subtle', '.btn-text',
    // 分段切换器（btn-check 的 label 本体；选中态单独取）
    '.btn-check', '.btn-check:has(input:checked)',
    '.badge', '.badge-subtle',
    '.menu-item', '.alert',
    '.app-page-title', '.app-page-sub', '.app-list-hint', '.fg-3',
    'table.app-table thead th', 'table.app-table tbody td',
  ];

  const seen = new Map();
  const issues = [];
  const icons = [];

  SELECTORS.forEach((sel) => {
    document.querySelectorAll(sel).forEach((el) => {
      if (!el.offsetParent && el.tagName !== 'TH') { return; }
      // 第三方编辑器（wangEditor）内部控件不在我们的设计系统范围内
      if (el.closest('.w-e-text-container, .w-e-toolbar, .w-e-menu')) { return; }
      const cs = getComputedStyle(el);
      if (cs.visibility === 'hidden' || cs.display === 'none') { return; }
      const bg = effectiveBg(el);
      const fg = toRgba(cs.color);
      const composited = [0, 1, 2].map((k) => fg[k] * fg[3] + bg[k] * (1 - fg[3]));
      const r = ratio(composited, bg);
      const size = parseFloat(cs.fontSize) || 14;
      const weight = parseInt(cs.fontWeight, 10) || 400;
      const large = size >= 24 || (size >= 18.66 && weight >= 700);
      const threshold = large ? 3.0 : 4.5;
      const cls = (el.className || '').toString().trim().replace(/\s+/g, '.');
      const key = sel + '|' + cls + '|' + hex(bg) + '|' + hex(composited);
      const row = {
        sel, cls, fg: hex(composited), bg: hex(bg),
        ratio: Math.round(r * 100) / 100, size: Math.round(size * 10) / 10,
        threshold, sample: (el.textContent || '').trim().slice(0, 12),
      };
      if (!seen.has(key) || seen.get(key).ratio > row.ratio) { seen.set(key, row); }
      if (r < threshold && issues.findIndex((x) => x.key === key) < 0) {
        issues.push(Object.assign({ key }, row));
      }
    });
  });

  // 纯图标按钮：必须有无障碍名称
  document.querySelectorAll('button, a.btn-solid, a.btn-outline, a.btn-subtle').forEach((el) => {
    if (!el.offsetParent) { return; }
    if (el.closest('.w-e-text-container, .w-e-toolbar, .w-e-menu')) { return; }
    const text = (el.textContent || '').trim();
    if (text) { return; }
    const label = el.getAttribute('aria-label') || el.getAttribute('title') || '';
    if (!label.trim()) {
      icons.push({
        html: el.outerHTML.slice(0, 120).replace(/\s+/g, ' '),
        cls: (el.className || '').toString().trim(),
      });
    }
  });

  return { issues, icons, combos: [...seen.values()].length };
}"""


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


def dump_palette(store) -> int:
    """打印「语义色 × 组件」的实算前景/背景与对比度，调色时用。"""
    from playwright.sync_api import sync_playwright

    js = r"""() => {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 1;
      const ctx = canvas.getContext('2d', { willReadFrequently: true });
      const toRgba = (str) => {
        ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = 'rgba(0,0,0,0)'; ctx.fillStyle = str;
        ctx.fillRect(0, 0, 1, 1);
        const d = ctx.getImageData(0, 0, 1, 1).data;
        return [d[0], d[1], d[2], d[3] / 255];
      };
      const lum = (c) => {
        const f = (v) => { const x = v / 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };
        return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
      };
      const ratio = (a, b) => {
        const l1 = lum(a), l2 = lum(b);
        const hi = Math.max(l1, l2), lo = Math.min(l1, l2);
        return (hi + 0.05) / (lo + 0.05);
      };
      const hex = (c) => '#' + c.slice(0, 3).map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
      const themes = ['primary', 'secondary', 'success', 'danger', 'warning', 'info'];
      const kinds = [
        ['badge', 'badge'],
        ['badge-subtle', 'badge badge-subtle'],
        ['btn-solid', 'btn-solid'],
        ['btn-subtle', 'btn-subtle'],
        ['btn-outline', 'btn-outline'],
        ['alert', 'alert'],
      ];
      const box = document.createElement('div');
      box.style.cssText = 'position:fixed;left:0;top:0;z-index:99999;background:#fff;padding:8px;';
      // 必须挂到文档里，否则拿不到计算样式（脱离文档树的元素只有默认值）
      document.body.appendChild(box);
      const out = [];
      themes.forEach((theme) => {
        kinds.forEach(([name, cls]) => {
          const el = document.createElement('span');
          el.className = cls + ' theme-' + theme;
          el.textContent = 'Aa';
          el.style.marginRight = '6px';
          box.appendChild(el);
          const cs = getComputedStyle(el);
          const fg = toRgba(cs.color);
          let bg = toRgba(cs.backgroundColor);
          if (bg[3] < 0.999) {
            bg = [0, 1, 2].map((k) => bg[k] * bg[3] + 255 * (1 - bg[3])).concat(1);
          }
          out.push({
            theme, kind: name, fg: hex(fg), bg: hex(bg),
            ratio: Math.round(ratio(fg, bg) * 100) / 100,
          });
        });
      });

      // 分段切换器（btn-check）：未选 / 选中两种状态
      themes.forEach((theme) => {
        [false, true].forEach((checked) => {
          const label = document.createElement('label');
          label.className = 'btn-check btn-outline theme-' + theme;
          label.style.marginRight = '6px';
          const input = document.createElement('input');
          input.type = 'radio';
          input.name = 'pal-' + theme;
          input.checked = checked;
          label.appendChild(input);
          label.appendChild(document.createTextNode('Aa'));
          box.appendChild(label);
          const cs = getComputedStyle(label);
          const fg = toRgba(cs.color);
          let bg = toRgba(cs.backgroundColor);
          if (bg[3] < 0.999) {
            bg = [0, 1, 2].map((k) => bg[k] * bg[3] + 255 * (1 - bg[3])).concat(1);
          }
          out.push({
            theme, kind: checked ? 'btn-check:on' : 'btn-check:off',
            fg: hex(fg), bg: hex(bg),
            ratio: Math.round(ratio(fg, bg) * 100) / 100,
          });
        });
      });
      box.remove();
      return out;
    }"""

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        ctx.add_cookies([{
            "name": settings.SESSION_COOKIE_NAME, "value": store.session_key,
            "domain": "127.0.0.1", "path": "/",
        }])
        page = ctx.new_page()
        page.goto(BASE + "/docs/", wait_until="load")
        page.wait_for_timeout(300)
        rows = page.evaluate(js)
        browser.close()

    print("%-10s %-13s %-9s %-9s %s" % ("theme", "kind", "fg", "bg", "对比度"))
    bad = 0
    for row in rows:
        flag = "" if row["ratio"] >= 4.5 else "  ✗"
        if flag:
            bad += 1
        print("%-10s %-13s %-9s %-9s %5.2f%s"
              % (row["theme"], row["kind"], row["fg"], row["bg"], row["ratio"], flag))
    print("\n低于 4.5:1：%d 组" % bad)
    return 0


def dump_icons() -> int:
    """静态检查图标与文字的间距约定（不启动服务）。

    约定（见 07 设计系统 3.13）：图标在前必须带 `me-1`/`me-2`，
    图标在后必须带 `ms-1`；纯图标按钮必须有无障碍名称（浏览器审计里查）。
    """
    import re

    root = os.path.join(V2, "templates")
    icon_re = re.compile(r'<i class="bi ([^"]*)"[^>]*></i>')
    hits: list[tuple[str, str]] = []
    for base, _dirs, files in os.walk(root):
        for name in files:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            with open(path, encoding="utf-8") as fh:
                for lineno, line in enumerate(fh, 1):
                    for match in icon_re.finditer(line):
                        cls = match.group(1)
                        after = line[match.end():match.end() + 1]
                        before = line[max(0, match.start() - 1):match.start()]
                        # 模板标签（{%%}）不算文字；图标在文字**后面**看 ms-*，在前面看 me-*
                        after_text = bool(after) and not after.isspace() and after not in "<{"
                        before_text = bool(before) and not before.isspace() and before not in ">{}"
                        if before_text and "ms-" not in cls:
                            hits.append((os.path.relpath(path, V2),
                                         "L%d 图标前需要 ms-1：%s" % (lineno, line.strip()[:70])))
                        elif after_text and "me-" not in cls:
                            hits.append((os.path.relpath(path, V2),
                                         "L%d 图标后需要 me-1：%s" % (lineno, line.strip()[:70])))

    for path, msg in hits:
        print("✗ %s  %s" % (path, msg))
    print("\n图标间距不合规：%d 处" % len(hits))
    return 0 if not hits else 1


def dump_page(store, path: str) -> int:
    """打印某个页面所有被审计组合的实际前景/背景/对比度（调样式时定位用）。"""
    from playwright.sync_api import sync_playwright

    js = AUDIT_JS.replace("return { issues, icons, combos: [...seen.values()].length };",
                          "return { issues, icons, all: [...seen.values()] };")
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        ctx.add_cookies([{
            "name": settings.SESSION_COOKIE_NAME, "value": store.session_key,
            "domain": "127.0.0.1", "path": "/",
        }])
        page = ctx.new_page()
        page.goto(BASE + path, wait_until="load")
        page.wait_for_timeout(350)
        data = page.evaluate(js)
        browser.close()

    for row in sorted(data.get("all", []), key=lambda x: x["ratio"]):
        print("%5.2f  %-26s %-34s %s on %s  「%s」"
              % (row["ratio"], row["sel"], row["cls"][:34], row["fg"], row["bg"], row["sample"]))
    return 0


def main(argv: list[str]) -> int:
    from playwright.sync_api import sync_playwright

    min_ratio = 4.5
    if "--min" in argv:
        min_ratio = float(argv[argv.index("--min") + 1])

    if "--icons" in argv:
        return dump_icons()

    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=UID))
    store.save()

    server = subprocess.Popen(
        [sys.executable, "manage.py", "runserver", str(PORT), "--noreload",
         "--insecure", "--verbosity", "0"],
        cwd=V2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        if not wait_server():
            print("dev server 未启动")
            return 1

        if "--palette" in argv:
            return dump_palette(store)
        if "--dump" in argv:
            path = argv[argv.index("--dump") + 1]
            return dump_page(store, path)
        if "--themes" in argv:
            # 逐套配色审计：主要页面带 ?theme= 预览（导航、按钮、徽标、链接都跟着变）
            base_pages = [p for p in PAGES if p[1] in ("/docs/", "/manage/", "/users/")]
            pages = []
            for key in ("blue", "sky", "ink", "warm", "paper"):
                for label, path in base_pages:
                    sep = "&" if "?" in path else "?"
                    pages.append(("%s·%s" % (label, key), path + sep + "theme=" + key))
        else:
            pages = list(PAGES)
        doc = Doc.objects.order_by("-id").first()
        if doc:
            pages.append(("稿件编辑", "/docs/%d/edit/" % doc.id))
        rundown = Rundown.objects.order_by("-id").first()
        if rundown:
            pages.append(("节目单编排", "/rundown/%d/edit/" % rundown.id))

        total_issues = 0
        total_icons = 0
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx_kwargs = {"viewport": {"width": 1440, "height": 900}}
            if "--dark" in argv:
                ctx_kwargs["color_scheme"] = "dark"
            ctx = browser.new_context(**ctx_kwargs)
            ctx.add_cookies([{
                "name": settings.SESSION_COOKIE_NAME, "value": store.session_key,
                "domain": "127.0.0.1", "path": "/",
            }])
            page = ctx.new_page()
            for label, path in pages:
                page.goto(BASE + path, wait_until="load")
                page.wait_for_timeout(350)
                data = page.evaluate(AUDIT_JS)
                issues = [i for i in data["issues"] if i["ratio"] < min_ratio]
                total_issues += len(issues)
                total_icons += len(data["icons"])
                print("\n== %s %s（组合 %d）" % (label, path, data["combos"]))
                if not issues:
                    print("   对比度：全部达标")
                for item in sorted(issues, key=lambda x: x["ratio"]):
                    print("   ✗ %5.2f:1  %-28s %s 文字%s / 底色%s  %spx  「%s」"
                          % (item["ratio"], item["cls"][:28], item["sel"],
                             item["fg"], item["bg"], item["size"], item["sample"]))
                for icon in data["icons"]:
                    print("   ✗ 图标按钮缺无障碍名称：%s" % icon["cls"])
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=8)
        except Exception:  # noqa: BLE001
            server.kill()

    print("\n汇总：低于 %.1f:1 的组合 %d 个；无名称图标按钮 %d 个" % (min_ratio, total_issues, total_icons))
    return 0 if total_issues == 0 and total_icons == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
