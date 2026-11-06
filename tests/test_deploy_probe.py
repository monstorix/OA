"""部署后 URL 探测：区分「静态资源 404 / 403 / 类型错」这三类最常见的 nginx 配置问题。

由原 `tools/deploy_check.py` 完整迁入；脚本已退役。默认不跑（ops）：

    OA_TEST_BASE=http://<站点地址> python3 -m pytest -m ops tests/test_deploy_probe.py

自签证书可加 `OA_TEST_INSECURE=1` 跳过校验。典型症状是 Bootstrap bundle 被浏览器
拒绝（`disallowed MIME type ("text/html")`）——说明该 URL 没落到静态文件。
"""

from __future__ import annotations

import os
import ssl
import urllib.error
import urllib.request

import pytest

TARGETS = [
    ("/healthz", "json", "应用存活（应返回 ok=true）"),
    ("/static/app.css", "css", "主样式"),
    ("/static/vendor/bootstrap6/bootstrap.min.css", "css", "BS6 样式表"),
    ("/static/vendor/bootstrap6/bootstrap.bundle.min.js", "javascript", "BS6 脚本（ES module）"),
    ("/static/vendor/bootstrap-icons/bootstrap-icons.min.css", "css", "图标字体样式"),
    ("/static/bs_ui.js", "javascript", "交互脚本"),
]


def _ssl_context(insecure: bool) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _probe(base: str, path: str, insecure: bool) -> tuple[int, str]:
    url = base.rstrip("/") + path
    req = urllib.request.Request(url, headers={"User-Agent": "oa-deploy-check"})
    try:
        with urllib.request.urlopen(req, timeout=10, context=_ssl_context(insecure)) as resp:
            return resp.status, resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", "")
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc)[:80]


def _diagnose(status: int, ctype: str, expect: str) -> str:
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


@pytest.mark.ops
def test_static_and_health_endpoints():
    base = os.environ.get("OA_TEST_BASE", "http://127.0.0.1:8000")
    insecure = os.environ.get("OA_TEST_INSECURE") == "1"
    try:
        urllib.request.urlopen(base, timeout=5, context=_ssl_context(insecure))
    except Exception as exc:  # noqa: BLE001
        pytest.skip("站点不可达 %s：%s" % (base, exc))

    problems = []
    for path, expect, note in TARGETS:
        status, ctype = _probe(base, path, insecure)
        hint = _diagnose(status, ctype, expect)
        if hint:
            problems.append("   %-52s %-4s %-28s %s\n      -> %s" % (
                path, status or "-", (ctype or "-")[:28], note, hint))
    assert not problems, "探测 %s 发现 %d/%d 项异常：\n%s" % (
        base, len(problems), len(TARGETS), "\n".join(problems))
