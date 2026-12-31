"""pytest 共用 fixture。

`realdata` 用例直接使用当前 settings 指向的真实库（不创建测试库），
因此需要显式解除 pytest-django 的数据库访问拦截；这也保证默认的
unit / integration 用例仍然受框架隔离保护。
"""

from __future__ import annotations

import pytest

# 生产运行时只装 requirements.txt，不含 pytest-django；直接在生产解释器里跑 pytest
# 会在收集阶段抛出一串 ImproperlyConfigured，看不出真正原因。这里提前给出可操作的提示。
try:
    import pytest_django  # noqa: F401
except ModuleNotFoundError as exc:
    raise pytest.UsageError(
        "缺少 pytest-django：当前解释器只有运行时依赖（requirements.txt）。\n"
        "请用独立测试虚拟环境运行：\n"
        "  python3 -m venv .venv-test\n"
        "  .venv-test/bin/pip install -r requirements.txt -r requirements-dev.txt\n"
        "  .venv-test/bin/python -m pytest\n"
        "（不要在生产运行时环境里安装测试依赖；也不要用其他解释器的裸 `pytest`。）"
    ) from exc

from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client

from core.auth import populate_session
from core.models import OAUser


@pytest.fixture(autouse=True)
def _clear_oa_cache():
    """数据库在用例间回滚，进程内缓存也必须清空，避免权限/限流快照跨用例泄漏。"""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def admin_client(django_db_blocker):
    """真实库管理员会话（仅 realdata 用例使用）。

    账号解析复用 `tools/target_user.py`：默认找 admin 组账号，也可用
    `REGRESS_UID` 显式指定。没有可用账号时跳过，而不是报错。
    """
    from tools.target_user import admin_uid

    with django_db_blocker.unblock():
        try:
            uid = admin_uid()
        except Exception as exc:  # noqa: BLE001
            pytest.skip("真实库不可用（先用 --ds=oa.settings_postgres）：%s" % exc)
        if not uid:
            pytest.skip("没有可用管理员账号：请建 admin 组账号或设 REGRESS_UID")
        store = SessionStore()
        user = OAUser.objects.filter(pk=uid).first()
        if user is None:
            pytest.skip("管理员账号不存在：%s" % uid)
        populate_session(store, user)
        store.save()
        client = Client(HTTP_HOST="localhost")
        client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
        yield client


@pytest.fixture
def anon_client(django_db_blocker):
    """匿名会话 + 真实库访问（找回密码等未登录流程使用）。"""
    with django_db_blocker.unblock():
        yield Client(HTTP_HOST="localhost")


@pytest.fixture
def client_for_uid(django_db_blocker):
    """按账号 ID 生成签名会话客户端（多账号协作/权限用例）。"""
    with django_db_blocker.unblock():
        def make(uid: int) -> Client:
            store = SessionStore()
            populate_session(store, OAUser.objects.get(pk=int(uid)))
            store.save()
            client = Client(HTTP_HOST="localhost")
            client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
            return client

        yield make
