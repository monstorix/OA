"""权限目录契约：纯逻辑，默认套件即可拦截矩阵分组退化。"""

from __future__ import annotations

import pytest

from core.roles_views import _catalog_by_group

pytestmark = pytest.mark.unit


def test_catalog_groups_by_title():
    blocks = _catalog_by_group(set())
    titles = [b["title"] for b in blocks]
    dup = {t for t in titles if titles.count(t) > 1}
    assert not dup, "权限矩阵同组出现多个框：%s（CATALOG 末尾追加新权限后必须聚合）" % dup
    search = next(b for b in blocks if b["title"] == "检索与可见范围")
    keys = [i["key"] for i in search["items"]]
    assert keys == ["search.use", "search.scope.group", "search.scope.all"], keys
