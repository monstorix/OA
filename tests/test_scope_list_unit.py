"""可阅读范围与稿件列表范围辅助函数的纯逻辑测试。"""

from __future__ import annotations

import pytest

from core import scope

pytestmark = pytest.mark.unit


def _fake_perms(monkeypatch, perms: set[str]):
    monkeypatch.setattr(
        scope.rbac, "has_perm", lambda user, perm: perm in perms
    )


def test_list_scope_choices_follow_readable_scope(monkeypatch):
    monkeypatch.setattr(scope, "scope_of", lambda user: scope.SCOPE_OWN)
    assert scope.list_scope_choices(object()) == [
        {"key": "own", "label": "我的稿件"}
    ]
    monkeypatch.setattr(scope, "scope_of", lambda user: scope.SCOPE_GROUP)
    assert [item["key"] for item in scope.list_scope_choices(object())] == [
        "own", "group"
    ]
    monkeypatch.setattr(scope, "scope_of", lambda user: scope.SCOPE_ALL)
    assert [item["key"] for item in scope.list_scope_choices(object())] == [
        "own", "group", "all"
    ]


def test_default_list_scope_is_own_without_edit_any(monkeypatch):
    monkeypatch.setattr(scope, "scope_of", lambda user: scope.SCOPE_ALL)
    _fake_perms(monkeypatch, {"docs.view", "search.scope.all"})
    assert scope.default_list_scope(object()) == scope.SCOPE_OWN
    assert scope.resolve_list_scope(object(), "all") == scope.SCOPE_ALL
    assert scope.resolve_list_scope(object(), "bogus") == scope.SCOPE_OWN

    _fake_perms(monkeypatch, {"docs.view", "search.scope.all", "docs.edit.any"})
    assert scope.default_list_scope(object()) == scope.SCOPE_ALL
    assert scope.resolve_list_scope(object(), "") == scope.SCOPE_ALL
    assert scope.resolve_list_scope(object(), "own") == scope.SCOPE_OWN


def test_resolve_list_scope_rejects_out_of_range(monkeypatch):
    monkeypatch.setattr(scope, "scope_of", lambda user: scope.SCOPE_OWN)
    _fake_perms(monkeypatch, {"docs.view"})
    assert scope.resolve_list_scope(object(), "all") == scope.SCOPE_OWN
    assert scope.resolve_list_scope(object(), "group") == scope.SCOPE_OWN
