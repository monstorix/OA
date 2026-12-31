"""RBAC 快照缓存边界（纯逻辑，不连库）。"""

from __future__ import annotations

import pytest
from django.core.cache import cache

from core import rbac

pytestmark = pytest.mark.unit


def _snapshot(name: str) -> dict:
    return {"groups": {name: {"label": name, "perms": set(), "builtin": False}}, "users": {}}


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    rbac.bust_cache()
    yield
    cache.clear()


def test_snapshot_is_memoized_within_request_and_reused_across_requests(monkeypatch):
    calls = []

    def build():
        calls.append(1)
        return _snapshot("g%d" % len(calls))

    monkeypatch.setattr(rbac, "_build_snapshot", build)
    try:
        rbac.begin_request()
        first = rbac._snapshot()
        second = rbac._snapshot()
        assert first is second
        assert len(calls) == 1
    finally:
        rbac.end_request()
    third = rbac._snapshot()
    assert third["groups"].keys() == {"g1"}
    assert len(calls) == 1, "跨请求应复用共享缓存，而不是重新构建"

    rbac.bust_cache()
    rebuilt = rbac._snapshot()
    assert rebuilt["groups"].keys() == {"g2"}
    assert len(calls) == 2


def test_snapshot_failure_is_not_cached(monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("auth tables unavailable")

    monkeypatch.setattr(rbac, "_build_snapshot", boom)
    try:
        rbac.begin_request()
        one = rbac._snapshot()
        two = rbac._snapshot()
        assert one["users"] == {} and two["users"] == {}
        assert len(calls) == 2
        assert cache.get("%s" % (rbac._CACHE_SNAPSHOT_KEY % rbac._cache_version())) is None
    finally:
        rbac.end_request()
