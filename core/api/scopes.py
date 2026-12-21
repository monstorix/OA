"""API 能力目录（scope）兼容导出层。

目录真源已收口到 ``core.authorization``（HANDOVER/44）：scope 只回答“能做什么”，
不回答“能看哪些行”；行级范围由 ``ApiToken.data_scope``（服务令牌静态）或
``core.scope``（PAT/OAuth 按用户身份组实时推导）决定。
"""

from __future__ import annotations

from core.authorization import (
    ALL_SCOPES,
    DATA_POLICY_DELEGATED,
    DATA_POLICY_STATIC,
    SCOPE_CATALOG,
    SCOPE_DOCS_DELETED_READ,
    SCOPE_DOCS_READ,
    SCOPE_DOCS_TEXT,
    SCOPE_PERMISSIONS,
    SCOPE_RUNDOWNS_READ,
    SCOPE_SPECS,
    ScopeSpec,
    is_known_scope,
    order_scopes,
    permission_catalog_problems,
    scope_spec,
    scopes_for_permissions,
)


def label_for(scope: str) -> str:
    item = SCOPE_CATALOG.get(scope)
    return item["label"] if item else scope


def describe(scope: str) -> str:
    item = SCOPE_CATALOG.get(scope)
    return item["description"] if item else scope


def allowed_scopes_for(user) -> list[str]:
    """当前登录用户可签发的 scope；每次鉴权实时重算，组权限调整即时生效。"""
    if user is None or not getattr(user, "is_active", False):
        return []
    from core import rbac

    return scopes_for_permissions(rbac.permissions_for(user))


def scope_options(selected=(), allowed=None) -> list[dict]:
    chosen = set(selected or ())
    allowed_keys = set(ALL_SCOPES) if allowed is None else set(allowed)
    return [
        {
            "key": key,
            "label": label_for(key),
            "group": SCOPE_CATALOG[key]["group"],
            "description": describe(key),
            "checked": key in chosen,
        }
        for key in ALL_SCOPES
        if key in allowed_keys
    ]
