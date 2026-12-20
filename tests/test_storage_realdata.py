"""storage 组迁入（真实库部分）：回收站、存储池、正文清洗与编辑记录。

纯逻辑的 HTML 清洗在 `tests/test_storage_unit.py`。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from core import doclist, rbac
from core.common import to_int
from core.models import (
    Doc, DocPoolLog, DocRevision, OAUser, SiteSetting,
)

pytestmark = pytest.mark.realdata

MARKER = "__pytest_storage__"


@pytest.fixture
def admin_uid(django_db_blocker):
    from tools.target_user import admin_uid as resolve

    with django_db_blocker.unblock():
        uid = resolve()
    if not uid:
        pytest.skip("没有可用管理员账号")
    return uid


@pytest.fixture(autouse=True)
def _preclean(admin_client):
    Doc.objects.filter(title__startswith=MARKER).delete()
    yield


def test_preview_routes_to_readonly_page_and_escapes_content(admin_client, admin_uid):
    doc = Doc.objects.create(
        title=MARKER + " xss",
        content="<p>ok</p><script>alert(1)</script><img src=x onerror=alert(1)>",
        reporter_id=admin_uid, platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
    )
    try:
        # 旧预览接口已移除；正文统一在编辑/只读页按清洗结果转义输出
        assert admin_client.get("/docs/%d/preview/" % doc.id).status_code == 404
        html = admin_client.get("/docs/%d/edit/" % doc.id).content.decode("utf-8", "replace")
        assert "<script>alert(1)</script>" not in html, "编辑页仍输出原始 <script"
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html, "正文未按清洗结果转义"
        assert "ok" in html, "正常正文被误删"
    finally:
        Doc.objects.filter(pk=doc.id).delete()


def test_save_sanitizes_content(admin_client, admin_uid):
    doc = Doc.objects.create(
        title=MARKER + " save", content="<p>base</p>",
        reporter_id=admin_uid, platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
    )
    try:
        response = admin_client.post("/docs/save/%d/" % doc.id, {
            "DocTitle": MARKER + " save",
            "EditorContent": "<p>正文</p><script>alert(1)</script>",
            "baseVer": "1", "gjdata": "", "doctype": "0",
        })
        assert response.status_code in (302, 200), response.status_code
        stored = Doc.objects.filter(pk=doc.id).values_list("content", flat=True).first() or ""
        assert "<script" not in stored.lower(), "入库内容未清洗：%r" % stored[:60]
        assert "正文" in stored, "正常正文丢了"
    finally:
        Doc.objects.filter(pk=doc.id).delete()


def test_archive_pages_switch_modes(admin_client, admin_uid):
    for url in ("/docs/archive/", "/docs/recycle/"):
        assert admin_client.get(url).status_code == 200, "%s 返回非 200" % url

    html = admin_client.get("/docs/archive/").content.decode("utf-8", "replace")
    assert 'id="archiveForm"' in html, "记者口径缺少多选表"
    assert 'id="blockDate"' not in html, "两种口径同时出现，页面又乱了"
    assert 'name="reporters"' in html, "多选表缺少 reporters 字段"
    assert html.count("/docs/archive/apply/") >= 2, "批量操作或开关表单缺少 action"

    html = admin_client.get(
        "/docs/archive/?mode=date&from=2026-01-01&to=2026-12-31"
    ).content.decode("utf-8", "replace")
    assert 'id="blockDate"' in html and 'id="archiveForm"' not in html, "日期口径未替换记者多选表"
    assert "命中" in html, "日期口径没有给出命中数"
    assert "热区" in html and "冷备" in html, "日期命中缺少热区/冷备拆分"
    assert "/docs/archive/apply/" in html, "日期口径缺少执行表单"

    rid = Doc.objects.exclude(reporter_id__isnull=True).values_list("reporter_id", flat=True).first()
    if rid:
        name = OAUser.objects.filter(id=rid).values_list("username", flat=True).first() or ""
        if name:
            body = admin_client.get(
                "/docs/archive/", {"mode": "reporter", "kw": name}
            ).content.decode("utf-8", "replace")
            assert ("记者：%s" % name) in body, "搜索条件未回显"
            empty = admin_client.get(
                "/docs/archive/", {"mode": "reporter", "kw": "__no_such__"}
            ).content.decode("utf-8", "replace")
            assert "没有匹配" in empty, "无命中时缺空态"


def test_archive_validation_messages(admin_client):
    body = admin_client.post(
        "/docs/archive/apply/", {"mode": "reporter", "action": "archive"}, follow=True
    ).content.decode("utf-8", "replace")
    assert "未选择记者" in body, "空选择没有提示"
    body = admin_client.post(
        "/docs/archive/apply/", {"mode": "date", "from": "bad", "action": "archive"}, follow=True
    ).content.decode("utf-8", "replace")
    assert "格式不正确" in body, "非法日期没有提示"


def _restore_setting(key: str, value: str | None) -> None:
    if value is None:
        SiteSetting.objects.filter(setting_key=key).delete()
    else:
        SiteSetting.objects.update_or_create(
            setting_key=key, defaults={"setting_value": value}
        )


def test_archive_flow(admin_client, admin_uid):
    """端到端：归档→列表/检索隐藏→纳入查询后可见→还原。"""
    original = SiteSetting.objects.filter(setting_key="archive_include").first()
    original_value = original.setting_value if original else None
    day = datetime(2099, 12, 29, 8, 0)
    title = MARKER + " archived"
    doc = Doc.objects.create(
        title=title, content="<p>冷备</p>",
        reporter_id=admin_uid, platform_id="standard", status=0, ver=1, submitted_at=day, play_at=day,
    )
    try:
        response = admin_client.post("/docs/archive/apply/", {
            "mode": "date", "from": "2099-12-29", "to": "2099-12-29",
            "action": "archive",
        })
        assert response.status_code == 302, response.status_code
        assert Doc.objects.filter(pk=doc.id, pool=1).exists(), "归档未生效（pool 未置 1）"

        assert title not in admin_client.get("/docs/").content.decode("utf-8", "replace")
        assert title not in admin_client.get(
            "/search/?q=1&keyword=archived"
        ).content.decode("utf-8", "replace"), "归档稿仍出现在检索结果"

        admin_client.post("/docs/archive/apply/", {"action": "set_include", "on": "1"})
        assert title in admin_client.get("/docs/").content.decode("utf-8", "replace")
        assert title in admin_client.get(
            "/search/?q=1&keyword=archived"
        ).content.decode("utf-8", "replace"), "勾选纳入查询后检索仍不显示"

        admin_client.post("/docs/archive/apply/", {
            "mode": "date", "from": "2099-12-29", "to": "2099-12-29", "action": "restore",
        })
        assert Doc.objects.filter(pk=doc.id, pool=0).exists(), "还原未生效"
    finally:
        Doc.objects.filter(pk=doc.id).delete()
        _restore_setting("archive_include", original_value)


def test_include_toggle_persists(admin_client):
    original = SiteSetting.objects.filter(setting_key="archive_include").first()
    original_value = original.setting_value if original else None
    try:
        response = admin_client.post("/docs/archive/apply/", {"action": "set_include", "on": "1"})
        assert response.status_code == 302, response.status_code
        assert doclist.archive_include_enabled(), "开关未写入 site_settings"
        admin_client.post("/docs/archive/apply/", {"action": "set_include"})
        assert not doclist.archive_include_enabled(), "开关未按预期关闭"
    finally:
        _restore_setting("archive_include", original_value)


def test_doc_ids_never_reuse_holes(admin_client, admin_uid):
    """编号纯追加：彻底删除留下的空洞不得被新稿回填。"""
    a = Doc.objects.create(
        title=MARKER + " idA", content="<p>a</p>",
        reporter_id=admin_uid, platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
    )
    b = Doc.objects.create(
        title=MARKER + " idB", content="<p>b</p>",
        reporter_id=admin_uid, platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
    )
    try:
        assert b.id > a.id, "新建编号应递增：%s -> %s" % (a.id, b.id)
        doclist.hard_delete(a.id)  # 造一个中间空洞
        assert doclist.next_doc_id() >= b.id + 1, "取号回填了空洞"

        doclist.hard_delete(b.id)
        assert doclist.next_doc_id() > b.id, "尾号被复用"

        response = admin_client.post("/docs/save/0/", {
            "DocTitle": MARKER + " idNew",
            "EditorContent": "<p>new</p>",
            "baseVer": "0", "gjdata": "", "doctype": "0",
        })
        assert response.status_code in (302, 200), response.status_code
        new = Doc.objects.filter(title=MARKER + " idNew").first()
        assert new is not None, "新建稿件未入库"
        assert new.id > b.id, "新稿复用了早期 ID：%s" % new.id
    finally:
        Doc.objects.filter(pk__in=[a.id, b.id]).delete()
        Doc.objects.filter(title=MARKER + " idNew").delete()


def test_soft_delete_and_restore(admin_client, admin_uid):
    doc = Doc.objects.create(
        title=MARKER + " del", content="<p>x</p>",
        reporter_id=admin_uid, platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
    )
    try:
        doclist.soft_delete(doc.id, admin_uid)
        assert Doc.objects.filter(pk=doc.id, deleted_at__isnull=False).exists()
        html = admin_client.get("/docs/recycle/").content.decode("utf-8", "replace")
        assert MARKER + " del" in html, "回收站未列出软删稿件"
        assert admin_client.get("/docs/%d/preview/" % doc.id).status_code == 404, \
            "旧预览接口应已移除"
        doclist.restore(doc.id)
        assert Doc.objects.filter(pk=doc.id, deleted_at__isnull=True).exists()
    finally:
        Doc.objects.filter(pk=doc.id).delete()


def test_pool_log_and_overview(admin_client):
    """存储池台账：归档/还原各留一笔，总览显示冷备数，列表可按池+记者直达。"""
    reporter = OAUser.objects.create(username="__rg_pool_rep__", password="x")
    rbac.set_user_group(reporter.id, "reporter")
    before = DocPoolLog.objects.order_by("-id").values_list("id", flat=True).first() or 0
    a = b = None
    try:
        a = Doc.objects.create(
            title=MARKER + " poolA", content="<p>a</p>",
            reporter_id=reporter.id, platform_id="standard", status=1, ver=1,
            submitted_at=datetime(2099, 12, 31, 9), play_at=datetime(2099, 12, 31, 9),
        )
        b = Doc.objects.create(
            title=MARKER + " poolB", content="<p>b</p>",
            reporter_id=reporter.id, platform_id="standard", status=1, ver=1,
            submitted_at=datetime(2099, 12, 31, 10), play_at=datetime(2099, 12, 31, 10),
        )
        admin_client.post("/docs/archive/apply/", {
            "mode": "reporter", "reporters": str(reporter.id), "action": "archive"})
        assert Doc.objects.filter(id__in=[a.id, b.id], pool=1).count() == 2, "归档未生效"
        assert Doc.objects.filter(id__in=[a.id, b.id], pool_at__isnull=False).count() == 2, \
            "归档未记录入库时间"

        log = DocPoolLog.objects.filter(id__gt=before).order_by("-id").first()
        assert log is not None, "归档后没有写台账"
        assert log.action == "archive" and log.mode == "reporter", \
            "台账动作/口径不符：%s/%s" % (log.action, log.mode)
        assert log.doc_count == 2, "台账篇数不符：%s" % log.doc_count
        assert str(reporter.id) in log.reporter_ids.split(","), "台账未记记者 id"

        html = admin_client.get("/docs/archive/").content.decode("utf-8", "replace")
        assert "记者冷备总览" in html and "操作记录" in html
        assert reporter.username in html, "总览未列出记者"
        assert "复用条件" in html, "台账缺少复用条件入口"

        reused = admin_client.get(
            "/docs/archive/?mode=reporter&reporters=%d" % reporter.id
        ).content.decode("utf-8", "replace")
        assert "已选 1 位记者" in reused, "复用条件未复原勾选人数"

        cold = admin_client.get("/docs/?pool=1&reporter=%d" % reporter.id).content.decode("utf-8", "replace")
        assert MARKER + " poolA" in cold and MARKER + " poolB" in cold, "按池+记者筛选没取到冷备稿"
        assert "当前筛选" in cold, "列表缺少筛选提示"
        hot = admin_client.get("/docs/?pool=0&reporter=%d" % reporter.id).content.decode("utf-8", "replace")
        assert MARKER + " poolA" not in hot, "pool=0 仍出现冷备稿"

        admin_client.post("/docs/archive/apply/", {
            "mode": "date", "from": "2099-12-31", "to": "2099-12-31", "action": "archive"})
        assert Doc.objects.filter(id__in=[a.id, b.id], pool_at__isnull=False).count() == 2, \
            "按日期归档未记录入库时间"

        admin_client.post("/docs/archive/apply/", {
            "mode": "reporter", "reporters": str(reporter.id), "action": "restore"})
        assert Doc.objects.filter(id__in=[a.id, b.id], pool=0).count() == 2, "还原未生效"
        assert Doc.objects.filter(id__in=[a.id, b.id], pool_at__isnull=True).count() == 2, \
            "还原后未清空入库时间"
        assert DocPoolLog.objects.filter(id__gt=before).order_by("-id").first().action == "restore", \
            "还原未写台账"
    finally:
        ids = [item.id for item in (a, b) if item is not None]
        if ids:
            Doc.objects.filter(id__in=ids).delete()
        DocPoolLog.objects.filter(id__gt=before).delete()
        rbac.set_user_group(reporter.id, "")
        reporter.delete()


def test_history_precision(admin_client, admin_uid):
    """编辑记录只随正文文本变化：格式/元数据不产记录不涨版，跳号不串稿。"""
    title = MARKER + " hist"
    admin_client.post("/docs/save/0/", {
        "DocTitle": title, "EditorContent": "<p>初稿</p>",
        "baseVer": "0", "doctype": "0",
    })
    doc = Doc.objects.filter(title=title).order_by("-id").first()
    assert doc is not None, "实验稿件未入库"

    def _ver():
        return to_int(Doc.objects.filter(pk=doc.id).values_list("ver", flat=True).first(), 0)

    def _save(**overrides):
        current = Doc.objects.filter(pk=doc.id).values("title", "content").first() or {}
        payload = {
            "DocTitle": current.get("title") or title,
            "EditorContent": current.get("content") or "<p></p>",
            "baseVer": str(_ver()), "doctype": "0",
        }
        payload.update(overrides)
        return admin_client.post("/docs/save/%d/" % doc.id, payload)

    def _revisions():
        return list(DocRevision.objects.filter(doc_id=doc.id).order_by("ver"))

    try:
        ver0 = _ver()
        _save()
        assert _ver() == ver0, "空保存也涨了版号"
        assert not _revisions(), "空保存也写了修订"

        _save(EditorContent="<p>二次稿</p>")
        revs = _revisions()
        assert len(revs) == 1 and ("D\x1f" in revs[0].diff_html or "I\x1f" in revs[0].diff_html), \
            "正文改动无 diff 时未补差异：%r" % (revs[0].diff_html if revs else "")
        ver1 = _ver()
        assert ver1 == ver0 + 1, "正文变更应涨一版：%s -> %s" % (ver0, ver1)

        _save(title=title + "-改名")
        assert _ver() == ver1, "仅改标题不应涨版"
        assert len(_revisions()) == 1, "仅改标题不应新增记录"

        _save(title=title + "-改名", EditorContent="<p><strong>二次稿</strong></p>")
        assert _ver() == ver1, "纯格式调整不应涨版"
        assert len(_revisions()) == 1, "纯格式调整不应产记录"
        stored = Doc.objects.filter(pk=doc.id).values_list("content", flat=True).first()
        assert "<strong>" in (stored or ""), "格式调整未落库：%r" % stored

        _save(title=title + "-改名2", EditorContent="<p>三次稿</p>")
        revs = _revisions()
        assert len(revs) == 2 and "标题：" not in revs[-1].diff_html, \
            "正文记录混入元数据说明：%r" % (revs[-1].diff_html if len(revs) > 1 else "")
        vers = [item.ver for item in revs]
        assert vers == sorted(vers) and len(set(vers)) == len(vers), "修订版号重复或乱序：%s" % vers

        other = Doc.objects.create(
            title=MARKER + " hist-gap", content="<p>g</p>",
            reporter_id=admin_uid, platform_id="standard", status=0, ver=1, submitted_at=datetime.now(),
        )
        doclist.hard_delete(other.id)
        _save(title=title + "-改名2", EditorContent="<p>四次稿</p>")
        revs = _revisions()
        assert len(revs) == 3 and all(item.doc_id == doc.id for item in revs), \
            "跳号后记录串到了其它稿件"

        history_html = admin_client.get(
            "/docs/%d/history/" % doc.id
        ).content.decode("utf-8", "replace")
        assert "修改记录" in history_html, "修改记录独立页未渲染"
        assert "时间线" in history_html, "修改记录时间线未渲染"
    finally:
        Doc.objects.filter(pk=doc.id).delete()
        DocRevision.objects.filter(doc_id=doc.id).delete()
