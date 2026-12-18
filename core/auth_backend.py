"""Django auth backend：接入自定义 OAUser 与原生认证/权限体系。"""

from __future__ import annotations

from django.contrib.auth.backends import ModelBackend

from core.auth import authenticate as _authenticate
from core.models import OAUser


class OAUserBackend(ModelBackend):
    """认证入口；权限方法继承 Django ModelBackend。"""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get("username")
        if password is None:
            password = kwargs.get("password")
        if not username or password is None:
            return None
        return _authenticate(str(username), str(password))

    def get_user(self, user_id):
        user = OAUser.objects.filter(pk=user_id).first()
        if user is None or not self.user_can_authenticate(user):
            return None
        return user
