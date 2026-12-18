"""认证适配：Django 原生认证 + 旧口令格式兼容（bcrypt $2a$ / 遗留 MD5）。

新口令由 Django 首选 PBKDF2 生成；旧格式通过 core.hashers 校验，
登录成功时由 Django `check_password(setter=...)` 惰性升级。
"""

from __future__ import annotations

import hashlib
import logging

import bcrypt
from django.contrib.auth import (
    BACKEND_SESSION_KEY,
    HASH_SESSION_KEY,
    SESSION_KEY,
)
from django.contrib.auth.hashers import check_password, make_password
from django.utils.crypto import constant_time_compare

# 自定义 backend 路径；会话里记录它，避免未来切换认证方式时旧会话串用。
OA_BACKEND = "core.auth_backend.OAUserBackend"


def verify_password(raw: str, stored: str) -> bool:
    """验证口令。优先走 Django hashers，兼容尚未迁移的原始旧串。"""
    if not raw or not stored:
        return False
    try:
        if check_password(raw, stored):
            return True
    except Exception:  # noqa: BLE001 —— 损坏的哈希按失败处理
        pass
    if stored.startswith("$2"):
        try:
            return bcrypt.checkpw(raw.encode("utf-8"), stored.encode("utf-8"))
        except ValueError:
            return False
    if len(stored) == 32 and all(c in "0123456789abcdefABCDEF" for c in stored):
        return hashlib.md5(raw.encode("utf-8")).hexdigest().upper() == stored.upper()
    return False


def hash_password(raw: str) -> str:
    """生成 Django 原生口令哈希（首选 PBKDF2）。"""
    return make_password(raw)


def _check_and_upgrade(user, raw: str) -> bool:
    """校验口令并在算法过期时原地升级为 Django 首选算法。"""
    stored = user.password or ""
    upgraded: list[str | None] = [None]

    def setter(new_raw):
        user.set_password(new_raw)
        upgraded[0] = user.password

    ok = check_password(raw, stored, setter=setter)
    if ok and upgraded[0] is not None:
        from core.models import OAUser

        try:
            OAUser.objects.filter(pk=user.pk, password=stored).update(password=upgraded[0])
        except Exception:  # noqa: BLE001 —— 升级失败不该挡住登录
            logging.getLogger("oa.auth").warning(
                "旧口令升级失败 user=%s（本次登录已放行）", getattr(user, "id", "?"))
    return ok


def authenticate(username: str, password: str):
    """按用户名+口令认证；旧格式口令登录成功后惰性升级。"""
    from core.models import OAUser

    username = (username or "").strip()
    if not username or not password:
        return None
    user = OAUser.objects.filter(username=username).first()
    if user is None or not user.is_active:
        return None
    if _check_and_upgrade(user, password):
        return user
    # 旧站注册/登录按 Trim(密码) 处理；兼容带首尾空格的输入
    stripped = password.strip()
    if stripped != password and _check_and_upgrade(user, stripped):
        return user
    return None


def populate_session(session, user) -> None:
    """把用户写进 Django 原生会话键（测试夹具 / 诊断脚本复用）。

    生产登录走 `django.contrib.auth.login()`；这里保留同一套键名与 hash 语义，
    避免测试、pageprofile 等入口继续手写 `session["uid"]`。
    """
    session.cycle_key()
    session[SESSION_KEY] = str(user.pk)
    session[BACKEND_SESSION_KEY] = OA_BACKEND
    session[HASH_SESSION_KEY] = user.get_session_auth_hash()
    session.pop("uid", None)


def load_current_user(session):
    """从 Django 原生会话恢复用户；版本/口令变化或旧会话一律失效。"""
    from core.models import OAUser

    uid = session.get(SESSION_KEY)
    if not uid:
        # 迁移前的 signed cookie 只有 uid：不静默升级，强制重新登录更安全。
        if session.get("uid"):
            session.flush()
        return None
    if session.get(BACKEND_SESSION_KEY) != OA_BACKEND:
        session.flush()
        return None
    user = OAUser.objects.filter(pk=uid).first()
    if user is None or not user.is_active:
        session.flush()
        return None
    session_hash = session.get(HASH_SESSION_KEY) or ""
    if not session_hash or not constant_time_compare(
        session_hash, user.get_session_auth_hash()
    ):
        session.flush()
        return None
    return user
