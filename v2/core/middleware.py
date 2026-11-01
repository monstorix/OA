"""把会话用户挂到 request.user（替代旧站逐页 If Session("jb") 守卫）。"""

from core.auth import AnonymousOAUser, load_current_user


class CurrentUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.user = load_current_user(request.session) or AnonymousOAUser()
        return self.get_response(request)
