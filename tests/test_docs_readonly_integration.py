"""纯只读账号的编辑页只读模式集成测试（独立 PG 测试库）。"""

from __future__ import annotations

from datetime import datetime

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac
from core.auth import populate_session
from core.models import Doc, DocEditTabLock, OAUser

pytestmark = pytest.mark.integration


def _client(user: OAUser) -> Client:
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=user.id))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def test_readonly_edit_page_and_write_protection(db):
    rbac.save_group(
        "ro_full", "只读查看",
        {"docs.view", "search.scope.all", "docs.export"},
    )
    rbac.save_group("ro_basic", "只读本地", {"docs.view"})
    owner = OAUser.objects.create(username="__ro_owner__")
    rbac.set_user_group(owner.id, "reporter")
    reader = OAUser.objects.create(username="__ro_reader__")
    rbac.set_user_group(reader.id, "ro_full")
    basic = OAUser.objects.create(username="__ro_basic_user__")
    rbac.set_user_group(basic.id, "ro_basic")
    doc = Doc.objects.create(
        title="只读模式测试稿", content="<p>初始正文</p>", reporter=owner,
        platform_id="standard", status=0, ver=3, row_ver=2, submitted_at=datetime.now(),
    )
    rbac.bust_cache()

    client = _client(reader)
    page = client.get(reverse("docs_edit", args=[doc.id]))
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert 'data-read-only="1"' in html
    assert "查看稿件" in html
    assert "只读查看 · v" in html
    assert '>只读</span>' not in html, "只读徽章与状态条语义重复，应仅保留状态条"
    assert 'id="DocTitle"' in html and "readonly" in html
    assert "保存到服务器" not in html
    assert 'id="repPickerOpen"' not in html
    assert 'id="tagPickerOpen"' not in html
    assert "classifyBox" not in html
    assert 'id="draftBanner"' not in html
    assert "data-lock-url" not in html
    # 有 docs.export 时仍可打印/下载
    assert 'form="docPrintForm"' in html
    assert "下载文档" in html

    # 只读 + docs.export 打印可用（不再被 can_edit 拦截）
    printed = client.post("/docs/print/", {
        "doc_id": str(doc.id),
        "DocTitle": doc.title,
        "EditorContent": doc.content or "",
        "raw": "1",
    })
    assert printed.status_code == 200

    # 服务端写接口拒绝：保存、编辑锁都不能绕过页面隐藏
    saved = client.post(reverse("docs_save", args=[doc.id]), {
        "DocTitle": "试图篡改标题",
        "EditorContent": "<p>篡改</p>",
        "gjdata": "",
        "doctype": "standard",
        "doctypeTouched": "1",
        "status": "0",
        "baseVer": str(doc.ver),
        "rowVer": str(doc.row_ver),
    })
    assert saved.status_code == 403
    doc.refresh_from_db()
    assert doc.title == "只读模式测试稿"
    assert "篡改" not in (doc.content or "")

    lock = client.get(
        reverse("docs_edit_lock", args=[doc.id]) + "?act=hb"
    )
    assert lock.status_code == 403
    assert not DocEditTabLock.objects.filter(doc_id=doc.id, user_id=reader.id).exists()

    # 无新建权限：新建页仍被拦
    new_page = client.get(reverse("docs_new"))
    assert new_page.status_code in (302, 403)

    # 不在可见范围（无 scope.all）的只读账号仍不能进入编辑页
    denied = _client(basic).get(reverse("docs_edit", args=[doc.id]))
    assert denied.status_code == 302
    assert "denied=edit" in denied["Location"]
