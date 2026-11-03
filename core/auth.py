"""认证：复用旧库 oauser，兼容 bcrypt($2a$) 与遗留 UCase(MD5)。

旧站密码有两种形态：
1. G3Crypto.HashPassword 产出的 bcrypt（$2a$/60 字符）；
2. 早期遗留的 UCase(MD5(明文))（32 位十六进制）。
两者同时存在，验证时按前缀判定，不做数据迁移。
"""

from __future__ import annotations

import hashlib
import logging

import bcrypt
from django.conf import settings


class AnonymousOAUser:
    """未登录占位对象（提供模板所需的最小属性）。"""

    id = None
    username = ""
    urole = ""
    is_authenticated = False
    is_anonymous = True
    role = "guest"
    role_label = "未登录"

    def has_perm(self, perm: str, obj=None) -> bool:
        return False

    def has_perms(self, perms, obj=None) -> bool:
        return False


def role_of(urole: str | None) -> str:
    """（已废弃）中文角色名 → 代码角色。授权改由 core.rbac 处理，保留只为兼容脚本。"""
    return {"管理员": "admin", "编辑": "bj", "记者": "jz"}.get((urole or "").strip(), "jz")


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


def _is_legacy_md5(stored: str) -> bool:
    """旧站口令是无盐 MD5（32 位十六进制）——库泄露等同明文，登录时应顺手升级。"""
    import re

    return len(stored or "") == 32 and re.fullmatch(r"[0-9a-fA-F]{32}", stored) is not None


def _upgrade_hash(user, raw: str, stored: str) -> None:
    """把历史 MD5 口令就地升级为 bcrypt（登录成功后调用，用户无感）。

    带 `password=stored` 条件，避免与其它进程的并发改密互相覆盖；失败静默，
    不影响本次登录（升级是尽力而为）。
    """
    if not _is_legacy_md5(stored):
        return
    from core.models import OAUser

    try:
        OAUser.objects.filter(pk=user.id, password=stored).update(password=hash_password(raw))
    except Exception:  # noqa: BLE001 —— 升级失败不该挡住登录
        logging.getLogger("oa.auth").warning(
            "历史 MD5 口令升级失败 user=%s（本次登录已放行）", getattr(user, "id", "?"))
        return


def authenticate(username: str, password: str):
    """按用户名+口令认证，成功返回 OAUser，失败返回 None。

    认证成功时若存储仍是历史 MD5，立即重写为 bcrypt（惰性升级），
    这样不改密的老账号也会逐步脱离无盐哈希。
    """
    from core.models import OAUser

    username = (username or "").strip()
    if not username or not password:
        return None
    user = OAUser.objects.filter(username=username).first()
    if user is None:
        return None
    stored = user.password or ""
    if verify_password(password, stored):
        _upgrade_hash(user, password, stored)
        return user
    # 旧站注册/登录按 Trim(密码) 处理；兼容带首尾空格的输入与历史哈希
    stripped = password.strip()
    if stripped != password and verify_password(stripped, stored):
        _upgrade_hash(user, stripped, stored)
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
