"""稿件计分保存：单/多人稿件均可低于满分，得分支持一位小数。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client
from django.urls import reverse

from core import rbac
from core.auth import populate_session
from core.models import Doc, DocReporter, OAUser

pytestmark = pytest.mark.integration


def _client(uid: int) -> Client:
    store = SessionStore()
    populate_session(store, OAUser.objects.get(pk=uid))
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


@pytest.fixture
def editor_client(db):
    user = OAUser.objects.create(username="__score_editor__")
    rbac.set_user_group(user.id, "admin")
    rbac.bust_cache()
    return _client(user.id)


def _make_doc(title: str) -> Doc:
    return Doc.objects.create(
        title=title, platform_id="standard", status=1, submitted_at=datetime(2026, 11, 10, 9, 0),
    )


def _save(editor_client, month: str, doc: Doc, scores: dict[int, object]):
    pairs = ",".join(f"{doc.id}_{uid}" for uid in scores)
    payload = {
        "m": month,
        "pairs": pairs,
        **{f"s_{doc.id}_{uid}": str(score) for uid, score in scores.items()},
    }
    return editor_client.post(reverse("scores_save"), payload)


def test_single_reporter_can_save_below_full_score_with_decimal(editor_client):
    reporter = OAUser.objects.create(username="__score_single__")
    doc = _make_doc("短稿")
    DocReporter.objects.create(doc_id=doc.id, user_id=reporter.id, score=None)

    # 顺带覆盖 2.30 这类尾零写法：归一后按 2.3 保存
    response = _save(editor_client, "2026-11", doc, {reporter.id: "6.50"})

    assert response.status_code == 302
    assert "saved=1" in response["Location"]
    assert "skipped=0" in response["Location"]
    saved = DocReporter.objects.get(doc_id=doc.id, user_id=reporter.id)
    assert saved.score == Decimal("6.5")


def test_single_reporter_blank_clears_score(editor_client):
    reporter = OAUser.objects.create(username="__score_clear__")
    doc = _make_doc("清空计分")
    DocReporter.objects.create(doc_id=doc.id, user_id=reporter.id, score=Decimal("6.5"))

    response = _save(editor_client, "2026-11", doc, {reporter.id: ""})

    assert response.status_code == 302
    assert "saved=1" in response["Location"]
    assert DocReporter.objects.get(doc_id=doc.id, user_id=reporter.id).score is None


def test_multi_reporter_can_allocate_below_full_score(editor_client):
    first = OAUser.objects.create(username="__score_a__")
    second = OAUser.objects.create(username="__score_b__")
    doc = _make_doc("合作稿")
    DocReporter.objects.create(doc_id=doc.id, user_id=first.id, score=None)
    DocReporter.objects.create(doc_id=doc.id, user_id=second.id, score=None)

    # 6 分稿件分给 2 人：3+4=7 也允许（低于满分 8）
    partial = _save(editor_client, "2026-11", doc, {first.id: 3, second.id: 4})
    assert "saved=1" in partial["Location"]
    assert DocReporter.objects.get(doc_id=doc.id, user_id=first.id).score == 3
    assert DocReporter.objects.get(doc_id=doc.id, user_id=second.id).score == 4

    # 合计超过满分 8：整篇跳过，不覆盖上一次的有效值
    over = _save(editor_client, "2026-11", doc,
                 {first.id: Decimal("4.5"), second.id: 4})
    assert "saved=0" in over["Location"]
    assert "skipped=1" in over["Location"]
    assert DocReporter.objects.get(doc_id=doc.id, user_id=first.id).score == 3
    assert DocReporter.objects.get(doc_id=doc.id, user_id=second.id).score == 4

    # 满分 4+4 仍可保存
    full = _save(editor_client, "2026-11", doc, {first.id: 4, second.id: 4})
    assert "saved=1" in full["Location"]
    assert DocReporter.objects.get(doc_id=doc.id, user_id=first.id).score == 4
    assert DocReporter.objects.get(doc_id=doc.id, user_id=second.id).score == 4


def test_reporter_score_page_defaults_own_and_scope_switch(db):
    """记者进入计分默认只看本人，仍可用范围筛选切换本组/全部可读稿件。"""
    me = OAUser.objects.create(username="__sc_scope_me__")
    peer = OAUser.objects.create(username="__sc_scope_peer__")
    other = OAUser.objects.create(username="__sc_scope_other__")
    rbac.set_user_group(me.id, "reporter")
    rbac.set_user_group(peer.id, "reporter")
    rbac.set_user_group(other.id, "admin")
    rbac.bust_cache()

    own_doc = _make_doc("计分范围-本人稿")
    own_doc.reporter_id = me.id
    own_doc.save(update_fields=["reporter_id"])
    peer_doc = _make_doc("计分范围-同组稿")
    peer_doc.reporter_id = peer.id
    peer_doc.save(update_fields=["reporter_id"])
    other_doc = _make_doc("计分范围-他组稿")
    other_doc.reporter_id = other.id
    other_doc.save(update_fields=["reporter_id"])
    DocReporter.objects.bulk_create([
        DocReporter(doc_id=own_doc.id, user_id=me.id, score=None),
        DocReporter(doc_id=peer_doc.id, user_id=peer.id, score=None),
        DocReporter(doc_id=other_doc.id, user_id=other.id, score=None),
    ])

    client = _client(me.id)
    default = client.get(reverse("scores"), {"m": "2026-11"})
    default_html = default.content.decode("utf-8")
    assert default.status_code == 200
    assert "计分范围-本人稿" in default_html
    assert "计分范围-同组稿" not in default_html
    assert "计分范围-他组稿" not in default_html
    assert default.context["list_scope"] == "own"
    assert default.context["default_list_scope"] == "own"
    assert [item["key"] for item in default.context["list_scope_choices"]] == [
        "own", "group", "all",
    ]
    assert 'name="scope" value="all"' in default_html
    assert "data-auto-submit" in default_html

    group_html = client.get(
        reverse("scores"), {"m": "2026-11", "scope": "group"},
    ).content.decode("utf-8")
    assert "计分范围-本人稿" in group_html
    assert "计分范围-同组稿" in group_html
    assert "计分范围-他组稿" not in group_html

    all_resp = client.get(reverse("scores"), {"m": "2026-11", "scope": "all"})
    all_html = all_resp.content.decode("utf-8")
    assert "计分范围-本人稿" in all_html
    assert "计分范围-同组稿" in all_html
    assert "计分范围-他组稿" in all_html
    assert all_resp.context["list_scope"] == "all"
    assert "scope=all" in all_html, "切换范围后翻月/筛选链接应保留范围"
    assert all_resp.context["count_docs"] == 3
