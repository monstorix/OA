"""可见范围：从 tools/regress.py 的 scope 组原生化。

覆盖 own / group / all 三种授权在检索、列表、只读查看、冷备池开关上的端到端效果。
默认不执行：
    pytest -m realdata --ds=oa.settings_postgres tests/test_scope_realdata.py
"""

from __future__ import annotations

from datetime import datetime

import pytest

from core import permissions as perms_cat
from core import rbac
from core import scope as doc_scope
from core.models import Doc, OAUser, SiteSetting
from tools.target_user import admin_uid

pytestmark = pytest.mark.realdata

OTHER = "__pytest_scope_other__"
OWN = "__pytest_scope_own__"
POOL = "__pytest_pool_own__"


@pytest.fixture
def scope_env(admin_client, client_for_uid):
    reporter = next(
        (u for u in OAUser.objects.order_by("id")
         if u.id != admin_uid() and rbac.group_key_for(u) == "reporter"),
        None,
    )
    if reporter is None:
        pytest.skip("库内无 reporter 组账号")

    other_doc = Doc.objects.create(
        title=OTHER, content="<p>其他记者的稿件</p>",
        reporter_id=admin_uid(), platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
    )
    own_doc = Doc.objects.create(
        title=OWN, content="<p>本人稿件</p>",
        reporter_id=reporter.id, platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
    )

    group_key = rbac.group_key_for(reporter)
    spec = rbac.group_of(reporter)
    original = set(spec["perms"])
    SiteSetting.objects.filter(setting_key="archive_include").delete()
    if group_key in perms_cat.DEFAULT_GROUPS:
        baseline = set(perms_cat.DEFAULT_GROUPS[group_key]["perms"]) - {
            "search.scope.group", "search.scope.all",
        }
        rbac.save_group(group_key, spec["label"], baseline)
        rbac.bust_cache()

    try:
        yield {
            "reporter": reporter,
            "client": client_for_uid(reporter.id),
            "other_doc": other_doc,
            "own_doc": own_doc,
            "group_key": group_key,
            "label": spec["label"],
            "original": original,
        }
    finally:
        rbac.save_group(group_key, spec["label"], original)
        rbac.bust_cache()
        SiteSetting.objects.filter(setting_key="archive_include").delete()
        Doc.objects.filter(id__in=[other_doc.id, own_doc.id]).delete()


def _search(client, keyword: str) -> str:
    response = client.get("/search/?q=1&keyword=" + keyword)
    assert response.status_code == 200
    return response.content.decode("utf-8", "replace")


def test_own_scope_default(scope_env):
    other_link = "/docs/%d/edit/" % scope_env["other_doc"].id
    assert other_link not in _search(scope_env["client"], OTHER), "仅本人范围却检索到他人稿件"
    assert "/docs/%d/edit/" % scope_env["own_doc"].id in _search(scope_env["client"], OWN)
    assert scope_env["client"].get(
        "/docs/%d/preview/" % scope_env["other_doc"].id
    ).status_code == 404, "旧预览接口应已移除"


def test_page_shows_current_scope(scope_env):
    html = scope_env["client"].get("/search/").content.decode("utf-8")
    assert "当前可见范围" in html


def test_all_scope(scope_env):
    rbac.save_group(
        scope_env["group_key"], scope_env["label"],
        scope_env["original"] | {"search.scope.all"},
    )
    rbac.bust_cache()
    assert doc_scope.scope_of(scope_env["reporter"]) == doc_scope.SCOPE_ALL
    html = _search(scope_env["client"], OTHER)
    assert "/docs/%d/edit/" % scope_env["other_doc"].id in html
    assert scope_env["client"].get(
        "/docs/%d/edit/" % scope_env["other_doc"].id).status_code == 200


def test_group_scope(scope_env):
    rbac.save_group(
        scope_env["group_key"], scope_env["label"],
        scope_env["original"] | {"search.scope.group"},
    )
    rbac.bust_cache()
    assert doc_scope.scope_of(scope_env["reporter"]) == doc_scope.SCOPE_GROUP
    html = _search(scope_env["client"], OTHER)
    assert "/docs/%d/edit/" % scope_env["other_doc"].id not in html, "本组范围却看到外组稿件"


def test_list_uses_same_scope(scope_env):
    client = scope_env["client"]
    ours = "/docs/%d/edit/" % scope_env["other_doc"].id
    html = client.get("/docs/").content.decode("utf-8", "replace")
    assert ours not in html, "默认范围却看到他人稿件"
    assert "当前可见范围" in html

    rbac.save_group(
        scope_env["group_key"], scope_env["label"],
        scope_env["original"] | {"search.scope.all"},
    )
    rbac.bust_cache()
    # 记者可阅读全部稿件，但列表默认仍只看本人，通过范围筛选切换
    html = client.get("/docs/").content.decode("utf-8", "replace")
    assert ours not in html, "列表默认范围不应直接显示他人稿件"
    html = client.get("/docs/?scope=all").content.decode("utf-8", "replace")
    assert ours in html, "切换到全部范围后未出现只读查看入口"
    assert "只读查看（不可修改）" in html, "无编辑权却显示为可编辑"
    assert "data-pv=" not in html, "旧预览入口未清理"
    assert client.get("/docs/%d/edit/" % scope_env["other_doc"].id).status_code == 200


def test_archive_pool_toggle(scope_env):
    client = scope_env["client"]
    own_archived = Doc.objects.create(
        title=POOL, content="<p>x</p>", reporter_id=scope_env["reporter"].id,
        platform_id="standard", status=1, ver=1, submitted_at=datetime.now(), pool=1,
    )
    other = scope_env["other_doc"]
    other.pool = 1
    other.save(update_fields=["pool"])
    try:
        html = client.get("/docs/").content.decode("utf-8", "replace")
        assert POOL not in html, "自己的冷备稿仍出现在列表"
        assert "/docs/%d/edit/" % other.id not in html, "他人冷备稿出现在列表"
        assert "当前可见范围" in html

        SiteSetting.objects.update_or_create(
            setting_key="archive_include", defaults={"setting_value": "1"})
        html = client.get("/docs/").content.decode("utf-8", "replace")
        assert POOL in html, "开关开启后自己的冷备稿不可见"
        assert "/docs/%d/edit/" % other.id not in html, "开关绕过了 scope"

        SiteSetting.objects.update_or_create(
            setting_key="archive_include", defaults={"setting_value": "0"})
        html = client.get("/docs/").content.decode("utf-8", "replace")
        assert POOL not in html, "开关关闭后冷备稿仍可见"
    finally:
        own_archived.delete()
        other.pool = 0
        other.save(update_fields=["pool"])
