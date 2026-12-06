"""Django auth backend：把旧库 `oauser` 接入原生 authenticate 流程。

不安装 `django.contrib.auth` app、不迁移用户模型：旧库表结构、用户名唯一性与
RBAC 位掩码都保持不变，仅实现 Django backend 协议，供 `django.contrib.auth`
的 `authenticate()` / `login()` 使用。
"""

from __future__ import annotations

from core.auth import authenticate as _authenticate
from core.models import OAUser


class OAUserBackend:
    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get("username")
        if password is None:
            password = kwargs.get("password")
        if not username or password is None:
            return None
        return _authenticate(str(username), str(password))

    def get_user(self, user_id):
        return OAUser.objects.filter(pk=user_id).first()
