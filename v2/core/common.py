"""跨模块共用的纯函数与小常量。

这些实现此前在 7 个 `*_views.py` 里各存一份（`_to_int` / `_is_editor` / `_user_exists`
/ `_parse_date` / `SAFE_FILENAME` …）。行为大都是一致的，但已经出现过漂移——
`score_views` 的 `_is_editor` 用的是 `("admin", "editor")`，会把编辑角色 `bj` 误判为非编辑。
集中到本模块后只留一份，并作为后续拆分的公共底座。

原则：**只放与请求/响应无关的东西**（响应处理见 `core.http_utils`）。
"""

from __future__ import annotations

import re
from datetime import date

from core.models import OAUser

# 可编辑/可审核的角色：bj=编辑，admin=管理员
EDITOR_ROLES = frozenset({"bj", "admin"})

# 统一的日期解析口径（放宽到 1~2 位月日，兼容 "2026-1-2" 这类历史输入）
DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")

# 文件名净化：保留字母数字、汉字、点与连字符（其余替换为下划线）
SAFE_FILENAME = re.compile(r"[^\w\u4e00-\u9fff.-]+")

def to_int(raw, default: int = 0) -> int:
    """宽松转整数：None/空串/非法值一律返回 default（不抛异常）。"""
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default

def is_editor(user) -> bool:
    """是否具备编辑/管理员权限（记者为 False）。"""
    return getattr(user, "role", "") in EDITOR_ROLES

def user_exists(uid: int) -> bool:
    """用户是否存在（用于校验表单里的记者/审稿人 id）。"""
    return uid > 0 and OAUser.objects.filter(pk=uid).exists()

def parse_date(raw: str | None) -> date | None:
    """解析 YYYY-M-D；非法日期返回 None。"""
    text = (raw or "").strip()
    match = DATE_RE.match(text)
    if not match:
        return None
    try:
        return date(*(int(x) for x in match.groups()))
    except ValueError:
        return None

def parse_ids(source) -> list[int]:
    """把批量勾选的 id 解析成去重后的正整数列表。

    兼容三种形态：
    - QueryDict/表单对象（优先读 `ids` 的多值）；
    - `["1,2", "3"]` 这样的字符串列表；
    - 单个 `"1,2,3"` 字符串。
    """
    raw: list[str] = []
    if hasattr(source, "getlist"):
        raw = source.getlist("ids") or [source.get("ids", "")]
    elif isinstance(source, str):
        raw = [source]
    else:
        raw = list(source or [])

    values: list[int] = []
    for chunk in raw:
        for piece in str(chunk or "").split(","):
            piece = piece.strip()
            if not piece.isdigit():
                continue
            value = int(piece)
            if 0 < value <= 999999999 and value not in values:
                values.append(value)
    return values

def password_error(pass1: str, pass2: str | None = None) -> str:
    """口令校验：长度 6-32；传了 pass2 时要求两次一致。返回错误文案，空串表示通过。"""
    if len(pass1) < 6 or len(pass1) > 32:
        return "密码必须为 6-32 位"
    if pass2 is not None and pass1.strip() != pass2.strip():
        return "两次输入的密码不一致"
    return ""

def username_error(name: str) -> str:
    """用户名校验：非空、≤20 字、无控制字符。返回错误文案，空串表示通过。"""
    if not name:
        return "用户名不能为空"
    if len(name) > 20:
        return "用户名不能超过 20 字"
    if any(ord(ch) < 32 for ch in name):
        return "用户名不能包含换行或控制字符"
    return ""
