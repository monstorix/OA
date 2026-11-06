"""API 令牌的管理操作：CLI `apitoken` 与管理页共用同一套校验与写入。

把「签发 / 列表 / 吊销」放在这里，而不是各自在命令和视图里再写一遍：
两侧必须表现一致（同样拒绝未知 scope、同样按日期解析到期时间、同样只留哈希），
否则运维在页面上签发的令牌和命令行签发的令牌会出现口径差异。
"""

from __future__ import annotations

from datetime import datetime, time

from core.api.auth import create_token, hash_token, parse_scopes, scope_error


def parse_expires(raw: str):
    """`YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM:SS` → datetime；空串返回 None。

    只有日期时按当日 23:59:59 到期（与 CLI 原行为一致），避免“填了今天却已过期”。
    """
    raw = (raw or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            value = datetime.strptime(raw, fmt)
            if fmt == "%Y-%m-%d":
                value = datetime.combine(value.date(), time(23, 59, 59))
            return value
        except ValueError:
            continue
    raise ValueError("到期日应为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS")


def create(name: str, scopes, expires: str = ""):
    """签发令牌，返回 `(明文, ApiToken)`；明文只应展示这一次。"""
    raw_scopes = scopes if isinstance(scopes, str) else ",".join(scopes or [])
    cleaned = parse_scopes(raw_scopes)
    error = scope_error(cleaned)
    if error:
        raise ValueError(error)

    cleaned_name = (name or "").strip()
    if not cleaned_name:
        raise ValueError("请填写用途/调用方名称")
    if len(cleaned_name) > 50:
        raise ValueError("用途/调用方名称不能超过 50 字")

    return create_token(cleaned_name, cleaned, parse_expires(expires))


def list_rows() -> list[dict]:
    """令牌列表（原始时间字段，展示层自行格式化）。"""
    from core.models import ApiToken

    now = datetime.now()
    return [
        {
            "id": row.id,
            "name": row.name,
            "scopes": parse_scopes(row.scopes),
            "created_at": row.created_at,
            "last_used_at": row.last_used_at,
            "expires_at": row.expires_at,
            "revoked": bool(row.revoked),
            "expired": bool(row.expires_at and row.expires_at <= now),
        }
        for row in ApiToken.objects.order_by("id")
    ]


def revoke(target: str) -> int:
    """按 id / 明文 / 哈希前缀吊销，返回影响行数；找不到时抛 ValueError。"""
    from core.models import ApiToken

    target = (target or "").strip()
    if target.isdigit():
        qs = ApiToken.objects.filter(pk=int(target))
    elif target.startswith("oa_"):
        qs = ApiToken.objects.filter(token_hash=hash_token(target))
    elif len(target) >= 8 and all(c in "0123456789abcdefABCDEF" for c in target):
        qs = ApiToken.objects.filter(token_hash__startswith=target.lower())
    else:
        raise ValueError("令牌标识应为 id、明文令牌，或至少 8 位哈希前缀")
    count = qs.update(revoked=True)
    if not count:
        raise ValueError("未找到匹配的令牌：%s" % target)
    return count
