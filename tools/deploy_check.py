#!/usr/bin/env python3
"""部署后 URL 探测：区分「静态资源 404 / 403 / 类型错」这三类最常见的 nginx 配置问题。

典型症状（本工具要解决的）：
    Loading module from ".../bootstrap.bundle.min.js" was blocked because of
    a disallowed MIME type ("text/html")
也就是该 URL 没落到静态文件，而是返回了 HTML（404 页或 Django 的错误页）。

用法：
    python3 tools/deploy_check.py --base http://192.168.1.89
    python3 tools/deploy_check.py --base https://oa.example.com --insecure

退出码：0 全部正常；1 有问题（每项附排查建议）。
"""
from __future__ import annotations

import argparse
import ssl
import sys
import urllib.error
import urllib.request

TARGETS = [
    ("/healthz", "json", "应用存活（应返回 ok=true）"),
    ("/static/app.css", "css", "主样式"),
    ("/static/vendor/bootstrap6/bootstrap.min.css", "css", "BS6 样式表"),
    ("/static/vendor/bootstrap6/bootstrap.bundle.min.js", "javascript", "BS6 脚本（ES module）"),
    ("/static/vendor/bootstrap-icons/bootstrap-icons.min.css", "css", "图标字体样式"),
    ("/static/bs_ui.js", "javascript", "交互脚本"),
]


def probe(base, path, insecure):
    url = base.rstrip("/") + path
    ctx = ssl.create_default_context()
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": "oa-deploy-check"})
    try:
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            return resp.status, resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", "")
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc)[:80]


def diagnose(status, ctype, expect):
    if status == 0:
        return "连接失败：检查地址/端口、防火墙、gunicorn 是否在 127.0.0.1:8000"
    if status == 403:
        return ("403：nginx 找到文件但无权读取——检查 staticfiles/ 权限与属主"
                "（chown -R www-data:www-data），以及 AppArmor 是否限制了该路径")
    if status == 404:
        return ("404：文件不存在——先跑 python3 manage.py collectstatic --noinput，"
                "再核对 nginx 的 alias 路径与结尾斜杠（location /static/ 必须配带斜杠的目录）")
    if status >= 500:
        return "%d：上游（gunicorn）异常，看 journalctl -u oa" % status
    if expect not in ctype:
        return ("Content-Type=%s（期望包含 %s）：该 URL 命中了别的 location——"
                "常见为 location / 的 proxy_pass 兜走，或 nginx 未 include mime.types"
                % (ctype or "空", expect))
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000", help="站点根地址（经 nginx）")
    ap.add_argument("--insecure", action="store_true", help="忽略自签证书校验")
    args = ap.parse_args()

    print("探测 %s" % args.base)
    bad = 0
    for path, expect, note in TARGETS:
        status, ctype = probe(args.base, path, args.insecure)
        hint = diagnose(status, ctype, expect)
        print("  %s %-52s %-4s %-28s %s" % (
            "✓" if not hint else "✗", path, status or "-", (ctype or "-")[:28], note))
        if hint:
            bad += 1
            print("      -> %s" % hint)
    print("\n%d 项异常" % bad if bad else "\n静态与健康检查全部正常")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
