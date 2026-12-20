"""请求级中间件：慢请求日志 + 旧浏览器承接（用户挂载已交给 Django AuthenticationMiddleware）。"""

import logging
import os
import time

from django.shortcuts import render

from core import review, rbac
from core.legacy import force_url, should_intercept


class LegacyBrowserMiddleware:
    """IE / 旧 EdgeHTML：就地渲染提示页（单次拦截，不跳转）。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if should_intercept(request):
            return render(request, "core/legacy.html", {"force_url": force_url(request)}, status=200)
        return self.get_response(request)


class SlowRequestMiddleware:
    """记录耗时超过阈值的请求（含状态码），可附上逐条 SQL 耗时与身份。

    用途：生产出现 504/卡顿时，journal 里的这条会直接给出「哪个 URL、哪个用户、
    哪条 SQL 慢」，不用再猜。阈值默认 1000ms，可用 OA_SLOW_MS 调整；
    SQL 级明细需设 OA_SLOW_SQL=1（采集每请求 SQL 有开销，默认关闭）。
    """

    def __init__(self, get_response):
        self.get_response = get_response
        try:
            self.threshold = float(os.environ.get("OA_SLOW_MS", "1000"))
        except ValueError:
            self.threshold = 1000.0
        self.logger = logging.getLogger("oa.slow")
        # 逐条 SQL 采集有开销（Django 会复制每条 SQL 与参数）；默认关闭，
        # 排障时设 OA_SLOW_SQL=1 再开。总耗时与慢请求告警始终保留。
        self.capture_sql = os.environ.get("OA_SLOW_SQL", "0") == "1"

    def __call__(self, request):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        rbac.begin_request()
        review.begin_request()
        try:
            start = time.perf_counter()
            if self.capture_sql:
                with CaptureQueriesContext(connection) as ctx:
                    response = self.get_response(request)
                queries = ctx.captured_queries
            else:
                response = self.get_response(request)
                queries = None
            elapsed = (time.perf_counter() - start) * 1000
            if elapsed >= self.threshold:
                self.logger.warning(
                    "慢请求 %6.0fms %s %s -> %s user=%s(%s)",
                    elapsed, request.method, request.get_full_path()[:160],
                    getattr(response, "status_code", "?"),
                    getattr(request.user, "username", "?"), getattr(request.user, "id", "?"),
                )
                if queries is not None:
                    # 逐条 SQL 耗时（降序）：哪一条占了大头一目了然
                    entries = sorted(
                        ((float(q["time"]) * 1000, " ".join(q["sql"].split())) for q in queries),
                        reverse=True,
                    )
                    for ms, sql in entries[:6]:
                        self.logger.warning("  SQL %7.0fms %s", ms, sql[:200])
                    if len(entries) > 6:
                        self.logger.warning("  … 共 %d 条 SQL", len(entries))
            return response
        finally:
            rbac.end_request()
            review.end_request()
