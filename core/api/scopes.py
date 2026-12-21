"""API 能力目录（scope）。

scope 只回答“能做什么”，不回答“能看哪些行”；行级范围在
``ApiToken.data_scope``，由 ``core.api.policy`` 解释。
"""

from __future__ import annotations

SCOPE_DOCS_READ = "docs.read"
SCOPE_DOCS_TEXT = "docs.text"
SCOPE_DOCS_DELETED_READ = "docs.deleted.read"
SCOPE_RUNDOWNS_READ = "rundowns.read"

# 顺序就是管理页的展示顺序；新增 scope 必须同时补 label 与说明。
ALL_SCOPES = (
    SCOPE_DOCS_READ,
    SCOPE_DOCS_TEXT,
    SCOPE_DOCS_DELETED_READ,
    SCOPE_RUNDOWNS_READ,
)

SCOPE_CATALOG = {
    SCOPE_DOCS_READ: {
        "label": "稿件元数据",
        "group": "稿件",
        "description": "列表、详情、标签、记者、状态等元数据",
    },
    SCOPE_DOCS_TEXT: {
        "label": "稿件正文",
        "group": "稿件",
        "description": "html / plain / paragraphs 正文",
    },
    SCOPE_DOCS_DELETED_READ: {
        "label": "回收站同步",
        "group": "稿件",
        "description": "允许 include_deleted=1 读取回收站稿件",
    },
    SCOPE_RUNDOWNS_READ: {
        "label": "播出串联单",
        "group": "串联单",
        "description": "串联单头与条目",
    },
}


def label_for(scope: str) -> str:
    item = SCOPE_CATALOG.get(scope)
    return item["label"] if item else scope


def describe(scope: str) -> str:
    item = SCOPE_CATALOG.get(scope)
    return item["description"] if item else scope


# 个人访问令牌（PAT）可申请的 scope 与网页端权限的映射：能力不得超出本人已有权限。
SCOPE_PERMISSIONS = {
    SCOPE_DOCS_READ: ("docs.view",),
    SCOPE_DOCS_TEXT: ("docs.view",),
    SCOPE_DOCS_DELETED_READ: ("docs.recycle.view",),
    SCOPE_RUNDOWNS_READ: ("rundown.use",),
}


def allowed_scopes_for(user) -> list[str]:
    """当前登录用户可签发的 scope；每次鉴权实时重算，组权限调整即时生效。"""
    if user is None or not getattr(user, "is_active", False):
        return []
    from core import rbac

    return [
        key for key in ALL_SCOPES
        if any(rbac.has_perm(user, perm) for perm in SCOPE_PERMISSIONS[key])
    ]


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
