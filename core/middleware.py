"""请求级中间件：会话用户挂载 + 慢请求日志 + 旧浏览器承接。"""

import logging
import time

from django.shortcuts import render

from core.auth import AnonymousOAUser, load_current_user
from core.legacy import force_url, should_intercept


class CurrentUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.user = load_current_user(request.session) or AnonymousOAUser()
        return self.get_response(request)


class LegacyBrowserMiddleware:
    """IE / 旧 EdgeHTML：就地渲染提示页（单次拦截，不跳转）。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if should_intercept(request):
            return render(request, "core/legacy.html", {"force_url": force_url(request)}, status=200)
        return self.get_response(request)


class SlowRequestMiddleware:
    """记录耗时超过阈值的请求（含状态码）。

    用途：生产出现 504/卡顿时，先看 journal 里有没有这条——它直接给出「哪个 URL
    慢、慢在服务端多少毫秒」，避免只能靠猜（DB 锁等待 / worker 排队 / 慢查询）。
    阈值默认 1000ms，可用 OA_SLOW_MS 调整；只记超过阈值的一次，不刷日志。
    """

    def __init__(self, get_response):
        self.get_response = get_response
        try:
            import os
            self.threshold = float(os.environ.get("OA_SLOW_MS", "1000"))
        except ValueError:
            self.threshold = 1000.0
        self.logger = logging.getLogger("oa.slow")

    def __call__(self, request):
        start = time.perf_counter()
        response = self.get_response(request)
        elapsed = (time.perf_counter() - start) * 1000
        if elapsed >= self.threshold:
            self.logger.warning("慢请求 %6.0fms %s %s -> %s", elapsed, request.method,
                                request.get_full_path()[:160], getattr(response, "status_code", "?"))
        return response
