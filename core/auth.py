"""认证：复用旧库 oauser，兼容 bcrypt($2a$) 与遗留 UCase(MD5)。

旧站密码有两种形态：
1. G3Crypto.HashPassword 产出的 bcrypt（$2a$/60 字符）；
2. 早期遗留的 UCase(MD5(明文))（32 位十六进制）。
两者同时存在，验证时按前缀判定，不做数据迁移。
"""

from __future__ import annotations

import hashlib

import bcrypt
from django.conf import settings

ROLE_LABELS = {"jz": "记者", "bj": "编辑", "admin": "管理员"}

# 旧站 loginsave.asp 的角色归一规则（总监/副总/制片人/责任编辑 → 编辑权限）
_UROLE_TO_ROLE = {
    "管理员": "admin",
    "编辑": "bj",
    "记者": "jz",
    "总监": "bj",
    "副总": "bj",
    "制片人": "bj",
    "责任编辑": "bj",
}


class AnonymousOAUser:
    """未登录占位对象（提供模板所需的最小属性）。"""

    id = None
    username = ""
    urole = ""
    is_authenticated = False
    is_anonymous = True
    role = "guest"
    role_label = "未登录"


def role_of(urole: str | None) -> str:
    """中文角色名 → 权限代号（jz/bj/admin）。未知角色按记者处理。"""
    return _UROLE_TO_ROLE.get((urole or "").strip(), "jz")


def verify_password(raw: str, stored: str) -> bool:
    """按存储形态验证口令。空值、异常一律判失败。"""
    if not raw or not stored:
        return False
    if stored.startswith("$2"):
        try:
            return bcrypt.checkpw(raw.encode("utf-8"), stored.encode("utf-8"))
        except ValueError:
            return False
    if len(stored) == 32 and all(c in "0123456789abcdefABCDEF" for c in stored):
        return hashlib.md5(raw.encode("utf-8")).hexdigest().upper() == stored.upper()
    return False


def hash_password(raw: str) -> str:
    """产出与旧站 G3Crypto 同前缀的 bcrypt 哈希（双写期新密码用）。"""
    hashed = bcrypt.hashpw(
        raw.encode("utf-8"), bcrypt.gensalt(rounds=settings.PASSWORD_BCRYPT_ROUNDS)
    ).decode("utf-8")
    # bcrypt 库默认 $2b$，旧站按 $2a$ 判定；同算法版本，前缀等价
    if hashed.startswith("$2b$"):
        hashed = "$2a$" + hashed[4:]
    return hashed


def authenticate(username: str, password: str):
    """按用户名+口令认证，成功返回 OAUser，失败返回 None。"""
    from core.models import OAUser

    username = (username or "").strip()
    if not username or not password:
        return None
    user = OAUser.objects.filter(username=username).first()
    if user is None:
        return None
    stored = user.password or ""
    if verify_password(password, stored):
        return user
    # 旧站注册/登录按 Trim(密码) 处理；兼容带首尾空格的输入与历史哈希
    stripped = password.strip()
    if stripped != password and verify_password(stripped, stored):
        return user
    return None


def load_current_user(session):
    """从会话恢复用户；失效则清掉会话键，返回 None。"""
    from core.models import OAUser

    uid = session.get("uid")
    if not uid:
        return None
    user = OAUser.objects.filter(pk=uid).first()
    if user is None:
        session.pop("uid", None)
        return None
    return user
