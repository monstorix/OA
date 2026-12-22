"""授权目录契约：scope 真源、网页权限映射、端点声明与 OpenAPI 标注一致。"""

from __future__ import annotations

import json

import pytest

from core import authorization as authz
from core import permissions as perms_cat
from core.api import ALL_SCOPES
from core.api import scopes as api_scopes

pytestmark = pytest.mark.unit


def test_scope_catalog_is_self_consistent():
    assert authz.permission_catalog_problems() == []
    assert len(authz.SCOPE_SPECS) == len(ALL_SCOPES) >= 1
    assert len({spec.key for spec in authz.SCOPE_SPECS}) == len(authz.SCOPE_SPECS)
    # 当前所有能力都由网页权限派生的个人凭据可用；服务令牌行级范围另走静态 data_scope。
    assert all(spec.data_policy == authz.DATA_POLICY_DELEGATED for spec in authz.SCOPE_SPECS)
    for spec in authz.SCOPE_SPECS:
        assert spec.required_permissions
        for perm in spec.required_permissions:
            assert perm in perms_cat.ALL_PERMS
            assert perm not in perms_cat.RETIRED_KEYS


def test_scope_catalog_derives_from_single_registry():
    assert tuple(spec.key for spec in authz.SCOPE_SPECS) == tuple(ALL_SCOPES)
    assert api_scopes.ALL_SCOPES == ALL_SCOPES
    assert api_scopes.SCOPE_PERMISSIONS == {
        spec.key: spec.required_permissions for spec in authz.SCOPE_SPECS
    }
    assert api_scopes.SCOPE_CATALOG == {
        spec.key: {
            "label": spec.label,
            "group": spec.group,
            "description": spec.description,
            "permissions": spec.required_permissions,
            "data_policy": spec.data_policy,
        }
        for spec in authz.SCOPE_SPECS
    }
    assert api_scopes.label_for("docs.read") == authz.SCOPE_SPEC_BY_KEY["docs.read"].label
    assert api_scopes.describe("docs.read") == authz.SCOPE_SPEC_BY_KEY["docs.read"].description


def test_scope_permission_projection_is_single_source():
    assert authz.scopes_for_permissions({"docs.view"}) == ["docs.read", "docs.text"]
    assert authz.scopes_for_permissions({"docs.recycle.view"}) == ["docs.deleted.read"]
    assert authz.scopes_for_permissions({"rundown.use"}) == ["rundowns.read"]
    # 站内能读即允许：任一稿件阅读/编辑/检索权限都可签发稿件读取 scope。
    for perm in ("docs.edit.own", "docs.edit.any", "search.use"):
        assert authz.scopes_for_permissions({perm}) == ["docs.read", "docs.text"]
    assert authz.scopes_for_permissions({"templates.manage"}) == []
    assert authz.scopes_for_permissions({"docs.view", "rundown.use"}) == [
        "docs.read", "docs.text", "rundowns.read",
    ]


def test_scope_options_respect_allowed_and_selected():
    options = api_scopes.scope_options(selected=("docs.text",), allowed=("docs.read", "docs.text"))
    assert [item["key"] for item in options] == ["docs.read", "docs.text"]
    assert [item["checked"] for item in options] == [False, True]
    assert all(item["label"] and item["description"] and item["group"] for item in options)


def test_api_endpoint_required_scopes_are_registered_and_non_empty():
    from core.api import views as api_views

    endpoints = {
        name: fn
        for name, fn in vars(api_views).items()
        if callable(fn) and hasattr(fn, "required_scopes")
    }
    assert endpoints, "应能扫描到 @api_endpoint 装饰的视图"
    for name, fn in endpoints.items():
        assert fn.required_scopes, "%s 未声明 scope" % name
        unknown = set(fn.required_scopes) - set(ALL_SCOPES)
        assert not unknown, "%s 声明了未知 scope：%s" % (name, sorted(unknown))


def test_openapi_scope_annotations_use_registry():
    from core import api_docs

    spec = json.loads(api_docs.openapi(None).content.decode("utf-8"))
    seen: set[str] = set()
    for path_item in spec["paths"].values():
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            for scope in operation.get("x-oa-scopes", []):
                assert scope in ALL_SCOPES, "OpenAPI 标注了未知 scope：%s" % scope
                seen.add(scope)
    assert seen == set(ALL_SCOPES)
