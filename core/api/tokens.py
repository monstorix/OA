"""API 令牌的管理操作：CLI `apitoken` 与管理页共用同一套校验与写入。

把「签发 / 编辑 / 轮换 / 列表 / 吊销」放在这里，而不是各自在命令和视图里再写一遍：
两侧必须表现一致（同样拒绝未知 scope、同样解析 data_scope、同样只留哈希），
否则运维在页面上签发的令牌和命令行签发的令牌会出现口径差异。
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from django.db import transaction

from core import syslog
from core.api.auth import create_token, hash_token, new_token, parse_scopes, scope_error
from core.api.policy import data_scope_summary, normalize_data_scope
from core.api.scopes import allowed_scopes_for

PAT_DEFAULT_DAYS = 90
PAT_MAX_DAYS = 365
PAT_DAY_OPTIONS = (30, 90, 180, 365)


def clean_pat_days(raw) -> int:
    """个人令牌有效期天数：空值按默认值；必须在 1..365 天内。"""
    text = str(raw if raw is not None else "").strip()
    if not text:
        return PAT_DEFAULT_DAYS
    try:
        days = int(text)
    except (TypeError, ValueError) as exc:
        raise ValueError("有效期应为整数天数") from exc
    if days < 1 or days > PAT_MAX_DAYS:
        raise ValueError("有效期应在 1-%d 天之间" % PAT_MAX_DAYS)
    return days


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


def _audit(token, action: str, before: dict, after: dict,
           actor_id=None, actor_name="") -> None:
    from core.models import ApiTokenAudit

    ApiTokenAudit.objects.create(
        token_id=token.id,
        actor_id=actor_id,
        actor_name=(actor_name or "")[:50],
        action=action,
        before_json=before or {},
        after_json=after or {},
    )


def _snapshot(token) -> dict:
    return {
        "name": token.name,
        "kind": getattr(token, "kind", "service"),
        "user_id": getattr(token, "user_id", None),
        "scopes": parse_scopes(token.scopes),
        "data_scope": token.data_scope or {},
        "expires_at": token.expires_at.isoformat() if token.expires_at else None,
    }


def _clean_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise ValueError("请填写用途/调用方名称")
    if len(cleaned) > 50:
        raise ValueError("用途/调用方名称不能超过 50 字")
    return cleaned


def _clean_scopes(scopes) -> list[str]:
    raw = scopes if isinstance(scopes, str) else ",".join(scopes or [])
    cleaned = parse_scopes(raw)
    error = scope_error(cleaned)
    if error:
        raise ValueError(error)
    return cleaned


def create(name: str, scopes, expires: str = "", data_scope=None,
           actor_id=None, actor_name=""):
    """签发令牌，返回 `(明文, ApiToken)`；明文只应展示这一次。"""
    cleaned = _clean_scopes(scopes)
    cleaned_name = _clean_name(name)
    normalized = normalize_data_scope(data_scope)
    expires_at = parse_expires(expires)
    with transaction.atomic():
        raw, token = create_token(
            cleaned_name, cleaned, expires_at,
            data_scope=normalized, created_by=actor_id,
        )
        after = _snapshot(token)
        _audit(token, "create", {}, after, actor_id, actor_name)
        syslog.log_event(
            actor_id=actor_id, actor_name=actor_name, category="api",
            action="api.create",
            summary="签发 API 令牌「%s」" % token.name,
            target_type="api_token", target_id=token.id,
            target_label=token.name,
            detail={"after": after},
        )
    return raw, token


def create_pat(user, name: str, scopes, days="", actor_id=None, actor_name=""):
    """登录用户自助签发个人访问令牌（PAT）；默认带有效期，范围随组实时生效。"""
    from core.models import ApiToken

    if user is None or not getattr(user, "id", None):
        raise ValueError("个人令牌必须绑定登录用户")
    cleaned = _clean_scopes(scopes)
    allowed = set(allowed_scopes_for(user))
    denied = [scope for scope in cleaned if scope not in allowed]
    if denied:
        raise ValueError("当前账号无权签发 scope：%s" % "、".join(denied))
    cleaned_name = _clean_name(name)
    day_count = clean_pat_days(days)
    expires_at = datetime.now() + timedelta(days=day_count)
    actor_id = actor_id or user.id
    actor_name = actor_name or getattr(user, "username", "") or ""
    with transaction.atomic():
        raw, token = create_token(
            cleaned_name, cleaned, expires_at,
            data_scope={}, created_by=actor_id,
            kind=ApiToken.KIND_PAT, user_id=user.id,
        )
        after = _snapshot(token)
        _audit(token, "create", {}, after, actor_id, actor_name)
        syslog.log_event(
            actor_id=actor_id, actor_name=actor_name, category="api",
            action="api.pat.create",
            summary="签发个人访问令牌「%s」（有效期 %d 天）" % (token.name, day_count),
            target_type="api_token", target_id=token.id,
            target_label=token.name,
            detail={"after": after, "days": day_count},
        )
    return raw, token


def update(token_id: int, name: str, scopes, expires: str = "", data_scope=None,
           actor_id=None, actor_name=""):
    """编辑已签发服务令牌的权限；不改变明文。PAT 由本人管理。"""
    from core.models import ApiToken

    row = ApiToken.objects.filter(pk=int(token_id)).first()
    if row is None:
        raise ValueError("令牌不存在")
    if row.kind == ApiToken.KIND_PAT:
        raise ValueError("个人访问令牌由本人在「我的资料」管理，管理员不能编辑")
    if row.revoked:
        raise ValueError("已吊销令牌不能编辑，请重新签发")
    before = _snapshot(row)
    row.name = _clean_name(name)
    row.scopes = ",".join(_clean_scopes(scopes))
    row.expires_at = parse_expires(expires)
    row.data_scope = normalize_data_scope(data_scope)
    after = _snapshot(row)
    with transaction.atomic():
        row.save(update_fields=["name", "scopes", "expires_at", "data_scope", "updated_at"])
        _audit(row, "update", before, after, actor_id, actor_name)
        field_labels = {
            "name": "名称",
            "scopes": "权限范围",
            "expires_at": "到期时间",
            "data_scope": "可见数据",
        }
        changed = [
            label for field, label in field_labels.items()
            if before.get(field) != after.get(field)
        ]
        if changed:
            syslog.log_event(
                actor_id=actor_id, actor_name=actor_name, category="api",
                action="api.update",
                summary="编辑 API 令牌「%s」：%s" % (
                    row.name, "、".join(changed)
                ),
                target_type="api_token", target_id=row.id,
                target_label=row.name,
                detail={"before": before, "after": after},
            )
    return row


def rotate(token_id: int, actor_id=None, actor_name=""):
    """轮换明文，保留 id/权限/范围；旧明文立即失效。"""
    from core.models import ApiToken

    row = ApiToken.objects.filter(pk=int(token_id)).first()
    if row is None:
        raise ValueError("令牌不存在")
    if row.revoked:
        raise ValueError("已吊销令牌不能轮换，请重新签发")
    before = _snapshot(row)
    raw = new_token()
    row.token_hash = hash_token(raw)
    with transaction.atomic():
        row.save(update_fields=["token_hash", "updated_at"])
        _audit(row, "rotate", before, _snapshot(row), actor_id, actor_name)
        syslog.log_event(
            actor_id=actor_id, actor_name=actor_name, category="api",
            action="api.rotate",
            summary="轮换 API 令牌「%s」明文" % row.name,
            target_type="api_token", target_id=row.id,
            target_label=row.name,
        )
    return raw, row


def _pat_range_summary(user) -> str:
    from core import rbac
    from core import scope as scope_service

    if user is None:
        return "随账号（用户已删除）"
    title = scope_service.title_of(scope_service.scope_of(user))
    rundown_text = "串联单：全部" if rbac.has_perm(user, "rundown.use") else "串联单：不可见"
    text = "随账号：%s；%s" % (title, rundown_text)
    if not getattr(user, "is_active", False):
        text += "（账号已停用）"
    return text


def list_rows(queryset=None) -> list[dict]:
    """令牌列表（原始时间字段，展示层自行格式化）；可传入已过滤/分页的行。"""
    from core.models import ApiToken

    now = datetime.now()
    rows = []
    if queryset is None:
        queryset = ApiToken.objects.select_related("user").order_by("id")
    for row in queryset:
        is_pat = getattr(row, "kind", "service") == ApiToken.KIND_PAT
        if is_pat:
            scope = {}
            summary = _pat_range_summary(getattr(row, "user", None))
        else:
            try:
                scope = normalize_data_scope(row.data_scope)
            except ValueError:
                scope = {"version": 1, "docs": {"mode": "all"}, "rundowns": {"mode": "all"}}
            summary = data_scope_summary(scope)
        user = getattr(row, "user", None)
        rows.append({
            "id": row.id,
            "name": row.name,
            "kind": getattr(row, "kind", "service"),
            "kind_label": "个人令牌" if is_pat else "服务令牌",
            "user_id": getattr(row, "user_id", None),
            "username": getattr(user, "username", "") if user is not None else "",
            "scopes": parse_scopes(row.scopes),
            "data_scope": scope,
            "data_scope_summary": summary,
            "created_by": row.created_by_id,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "last_used_at": row.last_used_at,
            "expires_at": row.expires_at,
            "revoked": bool(row.revoked),
            "expired": bool(row.expires_at and row.expires_at <= now),
        })
    return rows


def revoke(target: str, actor_id=None, actor_name="") -> int:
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
    rows = list(qs)
    if not rows:
        raise ValueError("未找到匹配的令牌：%s" % target)
    before = {row.id: _snapshot(row) for row in rows}
    names = [row.name for row in rows]
    with transaction.atomic():
        count = qs.update(revoked=True)
        for row in rows:
            row.revoked = True
            _audit(row, "revoke", before[row.id],
                   {**before[row.id], "revoked": True}, actor_id, actor_name)
        if len(rows) == 1:
            summary = "吊销 API 令牌「%s」" % names[0]
            label = names[0]
            target_id = rows[0].id
        else:
            summary = "吊销 %d 个 API 令牌：%s" % (len(rows), "、".join(names))
            label = names[0] if names else ""
            target_id = None
        syslog.log_event(
            actor_id=actor_id, actor_name=actor_name, category="api",
            action="api.revoke",
            summary=summary,
            target_type="api_token", target_id=target_id,
            target_label=label,
            detail={
                "token_ids": [row.id for row in rows],
                "names": names,
            },
        )
    return count
