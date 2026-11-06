"""regress 桥接：把尚未原生迁移的检查组逐个跑进 pytest。

这是**过渡层**，不是最终形态：pages/docs 两组已原生化，其余组先通过本文件
纳入统一入口，保证 `pytest -m realdata` 覆盖完整；随后按组改写为原生用例，
改完一组就从 `BRIDGED_GROUPS` 删除一组。

运行（必须指向真实库，且库内有管理员账号）：
    pytest -m realdata --ds=oa.settings_postgres tests/test_regress_bridge.py
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.realdata

# pages / docs / rundown_write / account / search 已原生化，不在此重复；
# dbconf 仍用 MariaDB 配置链，桥接保留。
BRIDGED_GROUPS = (
    "collab", "rundown", "misc", "common", "rbac",
    "legacy", "site", "theme", "paging", "storage",
    "frontend", "dbconf", "auth", "logs", "scope",
    "dbport", "native",
)


@pytest.fixture(scope="module")
def regress(django_db_blocker):
    """在真实库访问解锁的状态下导入，避免模块级 admin_uid() 被拦截。"""
    with django_db_blocker.unblock():
        try:
            from tools import regress as module
        except Exception as exc:  # noqa: BLE001
            pytest.skip("真实库不可用（先用 --ds=oa.settings_postgres）：%s" % exc)
        yield module


@pytest.mark.parametrize("group", BRIDGED_GROUPS)
def test_regress_group(regress, group):
    regress.RESULTS.clear()
    regress.GROUPS[group]()
    failures = [
        "%s：%s" % (name, detail)
        for name, ok, detail in regress.RESULTS
        if not ok
    ]
    assert not failures, "%s 组失败\n%s" % (group, "\n".join(failures))
