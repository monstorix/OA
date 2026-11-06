"""测试共用工具：页面抓取与旧框架残留标记。

从 `tools/regress.py` 抽出的最小公共部分，供 realdata 用例复用；
后续迁移 regress 各分组时继续在此沉淀，避免测试脚本互相 import。
"""

from __future__ import annotations

# 旧框架残留标记：任一页面出现即视为迁移回退
LEGACY_MARKERS = (
    "bulma", "data-lucide", "is-size-", "has-text-",
    "table-container", "form-select", "modal-card",
)


def fetch_ok(client, path: str) -> str:
    """请求页面并断言 200；返回解码后的 HTML。"""
    response = client.get(path)
    assert response.status_code == 200, "%s 返回 %s" % (path, response.status_code)
    return response.content.decode("utf-8", "replace")


def assert_no_legacy(html: str, path: str) -> None:
    hit = [marker for marker in LEGACY_MARKERS if marker in html]
    assert not hit, "%s 出现旧框架标记 %s" % (path, hit)
