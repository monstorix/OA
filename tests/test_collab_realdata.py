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
from core.models import Doc, DocRevision, OAUser
from tools.target_user import admin_uid

pytestmark = pytest.mark.realdata

MARKER = "__pytest_collab__"


def _cleanup() -> None:
    ids = list(Doc.objects.filter(DocTitle__startswith=MARKER).values_list("id", flat=True))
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


@pytest.fixture
def collab(admin_client, client_for_uid):
    candidates = list(OAUser.objects.exclude(id=admin_uid()).order_by("id"))
    other = next((u for u in candidates if rbac.has_perm(u, "docs.edit.any")), None)
    if other is None and candidates:
        other = candidates[0]
    if other is None:
        pytest.skip("库里只有一个账号，无法测双账号协作")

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
            "admin_user": OAUser.objects.get(pk=admin_uid()),
            "doc": doc,
        }
    finally:
        _cleanup()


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
        cur.execute("SELECT COUNT(*) FROM doc_edit_locks WHERE doc_id=%s", [doc.id])
        left = cur.fetchone()[0]
    assert left == 0, "保存后仍有 %d 条编辑锁未释放" % left
