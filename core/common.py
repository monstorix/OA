"""跨模块共用的纯函数与小常量。

这些实现此前在 7 个 `*_views.py` 里各存一份（`_to_int` / `_is_editor` / `_user_exists`
/ `_parse_date` / `SAFE_FILENAME` …）。行为大都是一致的，但已经出现过漂移——
`score_views` 的 `_is_editor` 用的是 `("admin", "editor")`，会把编辑角色 `bj` 误判为非编辑。
集中到本模块后只留一份，并作为后续拆分的公共底座。

原则：**只放与请求/响应无关的东西**（响应处理见 `core.http_utils`）。
"""

from __future__ import annotations

import re

from django.core.paginator import Paginator
from datetime import date

from core.models import OAUser

# 统一的日期解析口径（放宽到 1~2 位月日，兼容 "2026-1-2" 这类历史输入）
DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")

# 列表页默认每页条数（稿件表因行高更矮，另用 30，见 docs_list）
PAGE_SIZE = 20


def paginate(rows, raw_page, per_page: int = PAGE_SIZE) -> tuple[list, int, int, int]:
    """分页的唯一入口（内部用 Django `Paginator`，边界与越界夹取交给框架）。

    返回 `(items, page, total_pages, total)`：
    - `page` 已夹到 `1..total_pages`（空结果时 total_pages=1、page=1）；
    - 非法页码（`abc`、`0`、超大值）由 `get_page()` 统一处理，不再各页各写一遍；
    - `Paginator` 只 count 一次，避免「先手动 count 再切片」的重复查询。
    """
    paginator = Paginator(rows, per_page)
    # `get_page(0)` 会夹到**最后一页**（Django 把非正整数当越界），而用户输入 0
    # 更像是"没填"——先归一为 1，与旧实现（clamp_page）的行为保持一致。
    page_obj = paginator.get_page(max(1, to_int(raw_page, 1)))
    return list(page_obj.object_list), page_obj.number, paginator.num_pages, paginator.count


def total_pages_of(total: int, per_page: int = PAGE_SIZE) -> int:
    """（兼容保留）按总数算页数；新代码请用 `paginate()`。"""
    return max(1, (total + per_page - 1) // per_page)


def clamp_page(raw, total_pages: int) -> int:
    """把请求里的页码夹到 1..total_pages。"""
    return min(max(to_int(raw, 1), 1), total_pages)


def page_slice(rows, page: int, per_page: int = PAGE_SIZE) -> list:
    """按页码切片（Django QuerySet 与 list 都适用）。"""
    offset = (page - 1) * per_page
    return list(rows[offset:offset + per_page])


# 文件名净化：保留字母数字、汉字、点与连字符（其余替换为下划线）
SAFE_FILENAME = re.compile(r"[^\w\u4e00-\u9fff.-]+")

def to_int(raw, default: int = 0) -> int:
    """宽松转整数：None/空串/非法值一律返回 default（不抛异常）。"""
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default

def is_editor(user) -> bool:
    """是否具备「编辑任意稿件」权限（即旧口径的编辑/管理员）。

    兼容别名：新代码应直接用 `rbac.has_perm(user, "docs.edit.any")` 或模板里的 `can(...)`。
    """
    from core import rbac

    return rbac.has_perm(user, "docs.edit.any")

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

def prefix_text(pattern: str, platform: str, type_name: str, column_csv: str) -> str:
    """把标题前缀模板里的 {platform}/{type}/{col} 占位替换成【…】形式。

    审播单与串联单共用同一套模板列配置，此前的两份实现逐字相同。
    """
    text = pattern or ""
    if not text.strip():
        return ""
    text = text.replace("{platform}", f"【{platform}】" if platform else "")
    text = text.replace("{type}", f"【{type_name}】" if type_name else "")
    columns = "".join(f"【{item.strip()}】" for item in column_csv.split("、") if item.strip())
    return text.replace("{col}", columns)


# 常见弱口令（与新密码策略配套）：命中即拒绝。旧站允许 6 位且无黑名单，
# 导致大量账号使用同一批弱口令；新设/改密时从这里开始收紧。
WEAK_PASSWORDS = frozenset({
    "123456", "1234567", "12345678", "123456789", "1234567890",
    "111111", "11111111", "000000", "00000000", "888888", "88888888",
    "password", "passw0rd", "qwerty", "qwerty123", "abc123", "abc12345",
    "admin", "admin123", "administrator", "666666", "123123", "112233",
    "a123456", "1qaz2wsx", "qazwsx", "5201314", "woaini1314", "iloveyou",
})


def password_error(pass1: str, pass2: str | None = None) -> str:
    """口令校验：8-64 位、非全同字符、非常见弱口令；传了 pass2 时要求两次一致。"""
    if len(pass1) < 8 or len(pass1) > 64:
        return "密码必须为 8-64 位"
    if len(set(pass1)) == 1:
        return "密码不能是重复的同一字符"
    if pass1.strip().lower() in WEAK_PASSWORDS:
        return "密码过于常见，请更换更复杂的密码"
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
