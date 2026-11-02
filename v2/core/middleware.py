"""请求级中间件：会话用户挂载 + 旧浏览器承接。"""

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
