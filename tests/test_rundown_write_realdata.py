"""串联单写流程：从 tools/regress.py 的 rundown_write 组原生化。

默认不执行：
    pytest -m realdata --ds=oa.settings_postgres tests/test_rundown_write_realdata.py
"""

from __future__ import annotations

from datetime import date

import pytest

from core.models import Doc, Rundown, RundownItem

pytestmark = pytest.mark.realdata

MARKER = "__pytest_rd__"


def _cleanup() -> None:
    for rd in Rundown.objects.filter(title__startswith=MARKER):
        RundownItem.objects.filter(rundown_id=rd.id).delete()
        rd.delete()


@pytest.fixture
def rundown(admin_client):
    _cleanup()
    response = admin_client.post(
        "/rundown/create/",
        {
            "rdate": date.today().isoformat(),
            "title": MARKER,
            "remark": "回归",
            "tpl_id": "0",
            "colname": "回归栏目",
        },
    )
    assert response.status_code in (200, 302), "新建返回 %s" % response.status_code
    rd = Rundown.objects.filter(title__startswith=MARKER).order_by("-id").first()
    assert rd is not None, "串联单未落库"
    try:
        yield rd
    finally:
        _cleanup()


def _add_item(client, rd, **overrides) -> RundownItem:
    payload = {
        "colname": "回归条目栏目",
        "title": "回归条目",
        "reporter": "记者",
        "duration": "1:30",
        "source": "来源",
        "remark": "",
    }
    payload.update(overrides)
    response = client.post("/rundown/%d/items/add/" % rd.id, payload)
    assert response.status_code in (200, 302), "加条目返回 %s" % response.status_code
    return RundownItem.objects.filter(rundown_id=rd.id).order_by("id").last()


def test_create_persists(rundown):
    assert rundown.id
    assert rundown.title.startswith(MARKER)


def test_meta_save(admin_client, rundown):
    response = admin_client.post(
        "/rundown/%d/meta/" % rundown.id,
        {
            "title": MARKER + "改",
            "remark": "回归2",
            "tpl_id": "0",
            "colname": "回归栏目",
        },
    )
    assert response.status_code in (200, 302), "整单字段返回 %s" % response.status_code
    rundown.refresh_from_db()
    assert rundown.title == MARKER + "改"


def test_apply_column(admin_client, rundown):
    response = admin_client.post(
        "/rundown/%d/apply-col/" % rundown.id, {"colname": "回归新栏目"}
    )
    assert response.status_code in (200, 302), "应用栏目返回 %s" % response.status_code


def test_add_item_normalizes_duration(admin_client, rundown):
    item = _add_item(admin_client, rundown)
    assert item is not None
    assert item.duration in ("1:30", "01:30"), "时长未归一：%s" % item.duration


def test_batch_save_items(admin_client, rundown):
    item = _add_item(admin_client, rundown)
    key = "rn_%d_" % item.id
    response = admin_client.post(
        "/rundown/%d/items/save/" % rundown.id,
        {
            "rowOrder": str(item.id),
            key + "col": "回归栏目2",
            key + "title": "条目改名",
            key + "rep": "记者乙",
            key + "dur": "2分5秒",
            key + "src": "来源乙",
            key + "rem": "",
        },
    )
    assert response.status_code in (200, 302), "存条目返回 %s" % response.status_code
    item.refresh_from_db()
    assert item.title == "条目改名"
    assert item.duration == "2:05", "时长换算错：%s" % item.duration


def test_quick_edit_from_print_page(admin_client, rundown):
    item = _add_item(admin_client, rundown)
    response = admin_client.post(
        "/rundown/%d/items/quick-edit/" % rundown.id,
        {
            "n": "1",
            "i0": str(item.id),
            "c0": "快速栏目",
            "t0": "快速改名",
            "r0": "记者丙",
            "d0": "3:10",
            "s0": "快速来源",
            "m0": "",
        },
    )
    assert response.status_code == 200
    assert response.json().get("ok") is True
    item.refresh_from_db()
    assert item.title == "快速改名"


def test_move_item_down(admin_client, rundown):
    item = _add_item(admin_client, rundown)
    response = admin_client.post(
        "/rundown/%d/items/%d/move/down/" % (rundown.id, item.id), {}
    )
    assert response.status_code in (200, 302), "排序返回 %s" % response.status_code


def test_add_doc_item(admin_client, rundown):
    doc = Doc.objects.order_by("-id").first()
    if doc is None:
        pytest.skip("库内没有稿件可加入")
    before = RundownItem.objects.filter(rundown_id=rundown.id).count()
    response = admin_client.post(
        "/rundown/%d/items/add-doc/" % rundown.id, {"doc_id": str(doc.id)}
    )
    assert response.status_code in (200, 302), "加稿件返回 %s" % response.status_code
    after = RundownItem.objects.filter(rundown_id=rundown.id).count()
    assert after == before + 1


def test_append_docs(admin_client, rundown):
    doc = Doc.objects.order_by("-id").first()
    if doc is None:
        pytest.skip("库内没有稿件可追加")
    response = admin_client.post(
        "/rundown/append-docs/", {"rd": str(rundown.id), "ids": str(doc.id)}
    )
    assert response.status_code in (200, 302), "追加稿件返回 %s" % response.status_code


def test_picker_and_options(admin_client, rundown):
    for path in ("/rundown/pick/?rd=%d" % rundown.id, "/rundown/options/"):
        response = admin_client.get(path)
        assert response.status_code == 200, "%s 返回 %s" % (path, response.status_code)


def test_delete_item(admin_client, rundown):
    item = _add_item(admin_client, rundown)
    before = RundownItem.objects.filter(rundown_id=rundown.id).count()
    response = admin_client.post(
        "/rundown/%d/items/%d/delete/" % (rundown.id, item.id), {}
    )
    assert response.status_code in (200, 302), "删条目返回 %s" % response.status_code
    after = RundownItem.objects.filter(rundown_id=rundown.id).count()
    assert after == before - 1


def test_delete_rundown(admin_client, rundown):
    response = admin_client.post("/rundown/%d/delete/" % rundown.id, {})
    assert response.status_code in (200, 302), "删串联单返回 %s" % response.status_code
    assert not Rundown.objects.filter(pk=rundown.id).exists()


@pytest.mark.parametrize("fmt,shape", [
    ("word", "single"),
    ("word", "zip"),
    ("txt", "word"),
])
def test_export_returns_docx(admin_client, rundown, fmt, shape):
    """导出产物必须是 zip 容器（docx 实质上就是 zip）。"""
    response = admin_client.get(
        "/rundown/export/?ids=%d&fmt=%s&shape=%s" % (rundown.id, fmt, shape)
    )
    assert response.status_code == 200, "导出返回 %s" % response.status_code
    assert response.content[:2] == b"PK", "产物不是 zip/docx"
