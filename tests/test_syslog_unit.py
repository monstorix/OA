"""系统操作日志的纯逻辑契约（不连库）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core import syslog
from core.context_processors import NAV_SECTIONS

pytestmark = pytest.mark.unit


def test_category_catalog_order_and_labels():
    keys = [key for key, _label in syslog.CATEGORY_CHOICES]
    assert keys == ["site", "user", "review", "resource", "pool", "api", "doc"]
    assert syslog.category_label("pool") == "存储池"
    assert syslog.category_label("unknown") == "unknown"
    assert syslog.category_label("") == "其他"
    assert syslog.category_tone("api") == "theme-danger"
    assert syslog.category_tone("missing") == "theme-secondary"


def test_decorate_fills_display_fields_and_actor_fallback():
    row = SimpleNamespace(category="site", actor_name="")
    syslog.decorate(row)
    assert row.category_label == "站点配置"
    assert row.category_tone == "theme-secondary"
    assert row.actor_display == "—"

    named = SimpleNamespace(category="pool", actor_name="张三")
    syslog.decorate(named)
    assert named.actor_display == "张三"


def test_system_nav_folds_logs_into_manage_home_guarded_by_sysinfo():
    system = next(sec for sec in NAV_SECTIONS if sec["key"] == "system")
    assert not any(item[0] == "system_logs" for item in system["items"]), \
        "系统日志应作为管理概览的下钻子页，不再单独占用主导航"
    entry = next(item for item in system["items"] if item[0] == "manage_home")
    assert entry[1] == "管理概览" and entry[2] == "bi-speedometer2"
    assert "system_logs" in entry[3]
    assert entry[4] == "sysinfo.view"


@pytest.mark.parametrize(
    "path",
    [
        "templates/core/logs.html",
        "templates/core/manage.html",
        "templates/docs/archive.html",
    ],
)
def test_new_templates_avoid_machine_copy(path):
    import os

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    text = open(os.path.join(root, path), encoding="utf-8").read()
    for word in ("系统负责", "只负责", "用来", "补位", "幂等", "映射入口",
                 "二次展开", "附属设施", "权限位", "灰色项", "以下组合"):
        assert word not in text, "%s 出现机械化表述：%s" % (path, word)
