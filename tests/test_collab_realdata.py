"""双账号协作：从 tools/regress.py 的 collab 组原生化。

覆盖编辑锁双向可见、编辑页横幅、过期保存冲突页、覆盖保存与修订、锁释放。
默认不执行：
    pytest -m realdata --ds=oa.settings_postgres tests/test_collab_realdata.py
"""

from __future__ import annotations

from datetime import datetime

import pytest
from django.db import connection

from core import rbac
from core.models import Doc, DocRevision, OAUser, SiteSetting
from tools.target_user import admin_uid

pytestmark = pytest.mark.realdata

MARKER = "__pytest_collab__"


def _cleanup() -> None:
    ids = list(Doc.objects.filter(DocTitle__startswith=MARKER).values_list("id", flat=True))
    if not ids:
        return
    marks = ",".join(["%s"] * len(ids))
    with connection.cursor() as cur:
        for table in (
            "doc_tags", "doc_reporters", "doc_revisions",
            "doc_edit_locks", "doc_edit_tab_locks",
        ):
            try:
                cur.execute("DELETE FROM %s WHERE doc_id IN (%s)" % (table, marks), ids)
            except Exception:  # noqa: BLE001
                pass
        cur.execute("DELETE FROM doc WHERE id IN (%s)" % marks, ids)


@pytest.fixture
def collab(admin_client, client_for_uid):
    admin_id = admin_uid()
    candidates = list(OAUser.objects.exclude(id=admin_id).order_by("id"))
    other = next((u for u in candidates if rbac.has_perm(u, "docs.edit.any")), None)
    # 协作用例验的是锁与冲突，不是权限：库里没有第二个编辑时，
    # 临时给首个候选账号授予 editor，测完恢复（老测试库常常只有记者）。
    grant_key = ""
    previous_grant = None
    if other is None:
        if not candidates:
            pytest.skip("库里只有一个账号，无法测双账号协作")
        other = candidates[0]
        grant_key = "rbac_user_%d" % other.id
        previous_grant = (
            SiteSetting.objects.filter(pk=grant_key)
            .values_list("setting_value", flat=True).first()
        )
        SiteSetting.objects.update_or_create(
            pk=grant_key, defaults={"setting_value": "editor"})
        rbac.bust_cache()

    _cleanup()
    response = admin_client.post(
        "/docs/save/0/",
        {
            "DocTitle": MARKER,
            "EditorContent": "<p>初版</p>",
            "doctype": "0",
            "gjdata": "",
            "status": "0",
        },
    )
    assert response.status_code in (200, 302), "保存返回 %s" % response.status_code
    doc = Doc.objects.filter(DocTitle__startswith=MARKER).order_by("-id").first()
    assert doc is not None
    try:
        yield {
            "admin": admin_client,
            "other": client_for_uid(other.id),
            "other_user": other,
            "admin_user": OAUser.objects.get(pk=admin_id),
            "doc": doc,
        }
    finally:
        _cleanup()
        if grant_key:
            if previous_grant is None:
                SiteSetting.objects.filter(pk=grant_key).delete()
            else:
                SiteSetting.objects.update_or_create(
                    pk=grant_key, defaults={"setting_value": previous_grant})
            rbac.bust_cache()


def _doc(env) -> Doc:
    env["doc"].refresh_from_db()
    return env["doc"]


def test_create_sets_version_one(collab):
    assert int(_doc(collab).ver) == 1, "新稿版本应为 1"


def test_edit_lock_bidirectional(collab):
    url = "/docs/%d/edit-lock/" % _doc(collab).id
    first = collab["admin"].get(url + "?act=hb")
    assert first.status_code == 200
    assert first.json()["others"] == []

    seen_by_other = [o["name"] for o in collab["other"].get(url + "?act=hb").json()["others"]]
    assert seen_by_other == [collab["admin_user"].username]

    seen_by_admin = [o["name"] for o in collab["admin"].get(url + "?act=hb").json()["others"]]
    assert seen_by_admin == [collab["other_user"].username]


def test_edit_page_shows_other_editor(collab):
    # 先让对方通过心跳占锁：编辑页横幅只展示「他人」的锁
    url = "/docs/%d/edit-lock/" % _doc(collab).id
    assert collab["other"].get(url + "?act=hb").status_code == 200
    html = collab["admin"].get("/docs/%d/edit/" % _doc(collab).id).content.decode("utf-8")
    assert 'id="editLockBanner"' in html
    assert "%s 正在编辑" % collab["other_user"].username in html


def test_stale_save_enters_conflict_page(collab):
    doc = _doc(collab)
    response = collab["admin"].post(
        "/docs/save/%d/" % doc.id,
        {
            "DocTitle": MARKER,
            "EditorContent": "<p>A 的版本</p>",
            "baseVer": "1",
            "doctype": "0",
            "gjdata": "",
            "status": "0",
        },
    )
    assert response.status_code in (200, 302)
    _doc(collab).refresh_from_db()
    assert int(_doc(collab).ver) == 2

    response = collab["other"].post(
        "/docs/save/%d/" % doc.id,
        {
            "DocTitle": MARKER + "B",
            "EditorContent": "<p>B 的版本</p>",
            "baseVer": "1",
            "doctype": "0",
            "gjdata": "",
            "status": "0",
        },
    )
    html = response.content.decode("utf-8", "replace")
    assert response.status_code == 200
    assert "保存冲突" in html
    assert "以我的版本为准覆盖保存" in html
    assert MARKER + "B" in html
    _doc(collab).refresh_from_db()
    assert int(_doc(collab).ver) == 2, "冲突时不该写库"
    assert "A 的版本" in (_doc(collab).DocContent or ""), "冲突时正文被覆盖"


def test_force_save_writes_revision(collab):
    doc = _doc(collab)
    before = int(doc.ver)
    response = collab["other"].post(
        "/docs/save/%d/" % doc.id,
        {
            "DocTitle": MARKER + "B",
            "EditorContent": "<p>B 的版本</p>",
            "baseVer": str(before),
            "forceVer": str(before),
            "RevDiff": "I\x1fB 的版本",
            "doctype": "0",
            "gjdata": "",
            "status": "0",
        },
    )
    assert response.status_code == 302
    doc.refresh_from_db()
    assert int(doc.ver) == before + 1
    assert "B 的版本" in (doc.DocContent or "")
    assert DocRevision.objects.filter(doc_id=doc.id).count() >= 1

    with connection.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM doc_edit_tab_locks WHERE doc_id=%s", [doc.id])
        left = cur.fetchone()[0]
    assert left == 0, "保存后仍有 %d 条编辑锁未释放" % left


def test_metadata_only_save_advances_row_version(collab):
    """纯元数据保存不涨正文版号，但必须推进行版本并让旧页面冲突。"""
    doc = _doc(collab)
    before_ver = int(doc.ver)
    before_row = int(doc.row_ver)
    payload = {
        "DocTitle": MARKER + "M",
        "EditorContent": doc.DocContent or "<p></p>",
        "baseVer": str(before_ver),
        "rowVer": str(before_row),
        "doctype": "0",
        "gjdata": "",
        "status": "1",
    }
    response = collab["admin"].post("/docs/save/%d/" % doc.id, payload)
    assert response.status_code == 302
    doc.refresh_from_db()
    assert int(doc.ver) == before_ver, "纯元数据保存不应涨正文版号"
    assert int(doc.row_ver) == before_row + 1, "元数据保存必须推进行版本"

    stale = dict(payload, DocTitle=MARKER + "M-stale")
    response = collab["other"].post("/docs/save/%d/" % doc.id, stale)
    assert response.status_code == 200
    assert "保存冲突" in response.content.decode("utf-8", "replace")
    doc.refresh_from_db()
    assert int(doc.row_ver) == before_row + 1, "冲突时不该推进行版本"


def test_same_user_two_tabs_keep_independent_locks(collab):
    """同一用户两个标签页：释放一个不应删掉另一个的锁。"""
    doc = _doc(collab)
    client = collab["admin"]
    url = "/docs/%d/edit-lock/" % doc.id

    assert client.get(url + "?act=hb&tab=tab-a").status_code == 200
    assert client.get(url + "?act=hb&tab=tab-b").status_code == 200
    assert client.get(url + "?act=release&tab=tab-a").status_code == 200

    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM doc_edit_tab_locks WHERE doc_id=%s AND user_id=%s AND tab_key=%s",
            [doc.id, collab["admin_user"].id, "tab-b"],
        )
        assert cur.fetchone()[0] == 1, "释放 tab-a 后 tab-b 的锁应保留"

    assert client.get(url + "?act=release&tab=tab-b").status_code == 200
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM doc_edit_tab_locks WHERE doc_id=%s AND user_id=%s",
            [doc.id, collab["admin_user"].id],
        )
        assert cur.fetchone()[0] == 0
