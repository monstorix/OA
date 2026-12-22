"""授权目录（单点真源）：API scope 能力声明与网页权限的映射。

设计约定（HANDOVER/44）：
- 网页权限目录仍在 ``core.permissions``（由 Django auth_group/auth_permission 持久化），
  API scope 是面向外部凭据的能力投影，不写入 auth_permission 供身份组直接勾选；
- 新增/修改 scope 只改本文件的 ``SCOPE_SPECS``：标签、分组、说明、所需网页权限
  （满足任一即可签发，与 PAT/OAuth 的历史口径一致）与数据范围策略均由此派生；
- ``core.api.scopes`` 只做兼容导出与查询函数，不再另维护一份目录；
- ``data_policy="delegated"`` 表示 PAT/OAuth 的行级范围按主体（身份组/可见范围）
  每请求实时推导；服务令牌始终使用存储的静态 ``ApiToken.data_scope``。
"""

from __future__ import annotations

from dataclasses import dataclass

from core import permissions as permissions_catalog

DATA_POLICY_DELEGATED = "delegated"
DATA_POLICY_STATIC = "static"
VALID_DATA_POLICIES = frozenset({DATA_POLICY_DELEGATED, DATA_POLICY_STATIC})

SCOPE_DOCS_READ = "docs.read"
SCOPE_DOCS_TEXT = "docs.text"
SCOPE_DOCS_DELETED_READ = "docs.deleted.read"
SCOPE_RUNDOWNS_READ = "rundowns.read"


@dataclass(frozen=True)
class ScopeSpec:
    """单个 API scope 的声明；顺序即展示顺序与解析顺序。"""

    key: str
    label: str
    group: str
    description: str
    required_permissions: tuple[str, ...] = ()
    data_policy: str = DATA_POLICY_DELEGATED


SCOPE_SPECS: tuple[ScopeSpec, ...] = (
    ScopeSpec(
        key=SCOPE_DOCS_READ,
        label="稿件元数据",
        group="稿件",
        description="列表、详情、标签、记者、状态等元数据",
        required_permissions=("docs.view", "docs.edit.own", "docs.edit.any", "search.use"),
    ),
    ScopeSpec(
        key=SCOPE_DOCS_TEXT,
        label="稿件正文",
        group="稿件",
        description="html / plain / paragraphs 正文",
        required_permissions=("docs.view", "docs.edit.own", "docs.edit.any", "search.use"),
    ),
    ScopeSpec(
        key=SCOPE_DOCS_DELETED_READ,
        label="回收站同步",
        group="稿件",
        description="允许 include_deleted=1 读取回收站稿件",
        required_permissions=("docs.recycle.view",),
    ),
    ScopeSpec(
        key=SCOPE_RUNDOWNS_READ,
        label="播出串联单",
        group="串联单",
        description="串联单头与条目",
        required_permissions=("rundown.use",),
    ),
)

SCOPE_SPEC_BY_KEY: dict[str, ScopeSpec] = {spec.key: spec for spec in SCOPE_SPECS}

ALL_SCOPES: tuple[str, ...] = tuple(spec.key for spec in SCOPE_SPECS)

SCOPE_CATALOG: dict[str, dict] = {
    spec.key: {
        "label": spec.label,
        "group": spec.group,
        "description": spec.description,
        "permissions": spec.required_permissions,
        "data_policy": spec.data_policy,
    }
    for spec in SCOPE_SPECS
}

# 个人凭据（PAT / OAuth）可申请的 scope 上限：能力不得超出本人已有网页权限（满足任一权限）。
SCOPE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    spec.key: spec.required_permissions for spec in SCOPE_SPECS
}


def scope_spec(scope: str) -> ScopeSpec | None:
    return SCOPE_SPEC_BY_KEY.get(scope)


def is_known_scope(scope: str) -> bool:
    return scope in SCOPE_SPEC_BY_KEY


def order_scopes(scopes) -> list[str]:
    """按目录顺序去重，只保留已登记 scope。"""
    wanted = set(scopes or ())
    return [key for key in ALL_SCOPES if key in wanted]


def scopes_for_permissions(perms) -> list[str]:
    """给定网页权限集合，返回可签发的 scope（任一所需权限满足即可）。"""
    active = set(perms or ())
    return [
        spec.key
        for spec in SCOPE_SPECS
        if any(perm in active for perm in spec.required_permissions)
    ]


def permission_catalog_problems() -> list[str]:
    """目录自检：返回问题列表（契约测试与诊断使用）。"""
    problems: list[str] = []
    seen: set[str] = set()
    active_perms = set(permissions_catalog.ALL_PERMS)
    for spec in SCOPE_SPECS:
        if not spec.key:
            problems.append("scope 缺少 key")
            continue
        if spec.key in seen:
            problems.append("scope 重复：%s" % spec.key)
        seen.add(spec.key)
        if not spec.label.strip():
            problems.append("%s 缺少中文名" % spec.key)
        if not spec.group.strip():
            problems.append("%s 缺少分组" % spec.key)
        if not spec.description.strip():
            problems.append("%s 缺少说明" % spec.key)
        if not spec.required_permissions:
            problems.append("%s 未映射任何网页权限" % spec.key)
        for perm in spec.required_permissions:
            if perm in permissions_catalog.RETIRED_KEYS:
                problems.append("%s 引用了已退役权限：%s" % (spec.key, perm))
            elif perm not in active_perms:
                problems.append("%s 引用了不存在的网页权限：%s" % (spec.key, perm))
        if spec.data_policy not in VALID_DATA_POLICIES:
            problems.append("%s 的数据范围策略非法：%s" % (spec.key, spec.data_policy))
    return problems
