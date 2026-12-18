"""检索谓词与注解（纯逻辑）。"""

from __future__ import annotations

import pytest

from core import search_index

pytestmark = pytest.mark.unit


def test_kw_annotations_scope():
    assert set(search_index.kw_annotations()) == {
        search_index.PG_TITLE, search_index.PG_BODY,
    }
    assert set(search_index.kw_annotations("title")) == {search_index.PG_TITLE}
    assert set(search_index.kw_annotations("content")) == {search_index.PG_BODY}


def test_kw_predicate_lowercases_keyword():
    title = search_index.kw_predicate("ABC", "title")
    body = search_index.kw_predicate("ABC", "content")
    both = search_index.kw_predicate("ABC")
    assert (search_index.PG_TITLE + "__contains", "abc") in title.children
    assert (search_index.PG_BODY + "__contains", "abc") in body.children
    assert set(both.children) == set(title.children) | set(body.children)


def test_title_hit_case():
    case = search_index.title_hit_case("ABC")
    assert case.default.value == 0
    assert case.output_field.get_internal_type() == "IntegerField"
    assert (search_index.PG_TITLE + "__contains", "abc") in case.cases[0].condition.children
