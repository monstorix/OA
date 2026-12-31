"""性能整改回归：请求内快照复用、回收站清理与 GET 无副作用。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from core import rbac, review
from core.auth import populate_session
from core.models import Doc, OAUser

pytestmark = pytest.mark.integration


def _admin_client() -> Client:
    user = OAUser.objects.create(username="__perf_admin__")
    rbac.set_user_group(user.id, "admin")
    rbac.bust_cache()
    store = SessionStore()
    populate_session(store, user)
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def test_review_snapshot_is_request_scoped(db):
    review.begin_request()
    try:
        review.load_snapshot()
        with CaptureQueriesContext(connection) as caught:
            review.load_snapshot()
        assert caught.captured_queries == []
    finally:
        review.end_request()
    with CaptureQueriesContext(connection) as caught:
        review.load_snapshot()
    assert caught.captured_queries, "请求结束后必须重新查询，不能跨请求复用"


def test_recycle_get_has_no_purge_and_command_cleans_expired(db):
    client = _admin_client()
    old = Doc.objects.create(
        title="超期稿", content="<p>旧</p>",
        deleted_at=datetime.now() - timedelta(days=40),
    )
    fresh = Doc.objects.create(
        title="近期稿", content="<p>新</p>",
        deleted_at=datetime.now() - timedelta(days=1),
    )

    response = client.get("/docs/recycle/")
    assert response.status_code == 200
    assert Doc.objects.filter(pk=old.id).exists(), "GET 回收站不应写库删除"

    call_command("purge_recycle", "--days", "30", verbosity=0)
    assert not Doc.objects.filter(pk=old.id).exists()
    assert Doc.objects.filter(pk=fresh.id).exists()


def test_purge_logs_command_cleans_expired_entries(db):
    from core.models import LoginAttempt, SystemLog

    old_log = SystemLog.objects.create(
        created_at=datetime.now() - timedelta(days=200),
        category="site", action="old",
    )
    fresh_log = SystemLog.objects.create(
        created_at=datetime.now(), category="site", action="new",
    )
    old_attempt = LoginAttempt.objects.create(key="old-attempt-key")
    LoginAttempt.objects.filter(pk=old_attempt.pk).update(
        updated_at=datetime.now() - timedelta(hours=48)
    )
    fresh_attempt = LoginAttempt.objects.create(key="fresh-attempt-key")

    call_command(
        "purge_logs", "--system-days", "180", "--login-hours", "24",
        verbosity=0,
    )
    assert not SystemLog.objects.filter(pk=old_log.pk).exists()
    assert SystemLog.objects.filter(pk=fresh_log.pk).exists()
    assert not LoginAttempt.objects.filter(pk=old_attempt.pk).exists()
    assert LoginAttempt.objects.filter(pk=fresh_attempt.pk).exists()
