"""计分保存口径（纯逻辑）：单人稿件可不打满，多人稿件仍须分配合计等于满分。"""

from __future__ import annotations

import pytest

from core.score_views import _score_group_valid

pytestmark = pytest.mark.unit


def test_single_participant_can_be_below_full_score():
    assert _score_group_valid(1, 1, 6, 8) is True
    assert _score_group_valid(1, 1, 8, 8) is True
    assert _score_group_valid(1, 1, 0, 8) is True


def test_single_participant_blank_clears_score():
    assert _score_group_valid(1, 0, 0, 8) is True


def test_multi_participant_requires_full_allocation():
    assert _score_group_valid(2, 2, 8, 8) is True
    assert _score_group_valid(3, 3, 8, 8) is True
    assert _score_group_valid(2, 2, 7, 8) is False
    assert _score_group_valid(3, 2, 8, 8) is True, "其余人留空时，已填合计可等于满分"


def test_unsupported_participant_counts_are_rejected():
    assert _score_group_valid(0, 0, 0, 8) is False
    assert _score_group_valid(4, 4, 8, 8) is False
