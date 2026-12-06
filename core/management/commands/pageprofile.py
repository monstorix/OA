"""单页请求的 SQL 级诊断（生产定位慢页用）。

用法：
    python3 manage.py pageprofile --path "/docs/?page=654" --user admin
"""

import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from core.auth import populate_session
from core.models import OAUser


class Command(BaseCommand):
    help = "SQL profiling for a single page request"

    def add_arguments(self, parser):
        parser.add_argument("--path", default="/docs/")
        parser.add_argument("--user", default="admin")

    def handle(self, *args, **opts):
        user = OAUser.objects.filter(username=opts["user"]).first()
        store = __import__(
            "django.contrib.sessions.backends.signed_cookies",
            fromlist=["SessionStore"],
        ).SessionStore()
        populate_session(store, user)
        store.save()
        client = Client(HTTP_HOST="localhost")
        client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
        with CaptureQueriesContext(connection) as ctx:
            t0 = time.perf_counter()
            resp = client.get(opts["path"])
            ms = (time.perf_counter() - t0) * 1000
        self.stdout.write("HTTP %s, %.0f ms, %d SQL" % (
            resp.status_code, ms, len(ctx.captured_queries)))
        rows = sorted(
            ((float(q["time"]) * 1000, " ".join(q["sql"].split()))
             for q in ctx.captured_queries),
            reverse=True,
        )
        for ms, sql in rows:
            self.stdout.write("%9.1f ms  %s" % (ms, sql[:170]))
