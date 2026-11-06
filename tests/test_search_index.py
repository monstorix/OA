"""检索谓词与注解（PG / 非 PG 分支，纯逻辑）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core import search_index

pytestmark = pytest.mark.unit


@pytest.fixture
def pg_connection(monkeypatch):
    monkeypatch.setattr(search_index, "connection", SimpleNamespace(vendor="postgresql"))


@pytest.fixture
def other_connection(monkeypatch):
    monkeypatch.setattr(search_index, "connection", SimpleNamespace(vendor="mysql"))


def test_kw_annotations_pg_scope(pg_connection):
    assert set(search_index.kw_annotations()) == {
        search_index.PG_TITLE, search_index.PG_BODY,
    }
    assert set(search_index.kw_annotations("title")) == {search_index.PG_TITLE}
    assert set(search_index.kw_annotations("content")) == {search_index.PG_BODY}


def test_kw_annotations_other_vendor_returns_empty(other_connection):
    assert search_index.kw_annotations() == {}


def test_kw_predicate_pg_lowercases_keyword(pg_connection):
    title = search_index.kw_predicate("ABC", "title")
    body = search_index.kw_predicate("ABC", "content")
    both = search_index.kw_predicate("ABC")
    assert (search_index.PG_TITLE + "__contains", "abc") in title.children
    assert (search_index.PG_BODY + "__contains", "abc") in body.children
    assert set(both.children) == set(title.children) | set(body.children)


def test_kw_predicate_other_vendor_keeps_case(other_connection):
    title = search_index.kw_predicate("ABC", "title")
    assert ("DocTitlePlain__contains", "ABC") in title.children


def test_title_hit_case_pg(pg_connection):
    case = search_index.title_hit_case("ABC")
    assert case.default.value == 0
    assert case.output_field.get_internal_type() == "IntegerField"
    assert (search_index.PG_TITLE + "__contains", "abc") in case.cases[0].condition.children


def test_title_hit_case_other_vendor(other_connection):
    case = search_index.title_hit_case("ABC")
    assert ("DocTitlePlain__contains", "ABC") in case.cases[0].condition.children
