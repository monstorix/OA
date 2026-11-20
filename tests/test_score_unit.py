"""计分保存口径（纯逻辑）：单/多人稿件均可低于满分，合计不得超过满分。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from core.score_views import _score_group_valid

pytestmark = pytest.mark.unit


def test_single_participant_can_be_below_full_score():
    assert _score_group_valid(1, 1, Decimal("6"), 8) is True
    assert _score_group_valid(1, 1, Decimal("6.5"), 8) is True
    assert _score_group_valid(1, 1, Decimal("8"), 8) is True
    assert _score_group_valid(1, 1, Decimal("0"), 8) is True


def test_single_participant_blank_clears_score():
    assert _score_group_valid(1, 0, Decimal("0"), 8) is True


def test_multi_participant_can_allocate_below_full_score():
    # 6 分稿件分给 2 人：3+3 或 4+2 都允许
    assert _score_group_valid(2, 2, Decimal("6"), 8) is True
    assert _score_group_valid(2, 2, Decimal("7"), 8) is True
    assert _score_group_valid(3, 3, Decimal("6"), 8) is True
    assert _score_group_valid(2, 2, Decimal("8"), 8) is True
    assert _score_group_valid(3, 2, Decimal("8"), 8) is True, "其余人留空时，已填合计可等于满分"


def test_multi_participant_sum_cannot_exceed_full_score():
    assert _score_group_valid(2, 2, Decimal("8.1"), 8) is False
    assert _score_group_valid(3, 3, Decimal("9"), 8) is False


def test_unsupported_participant_counts_are_rejected():
    assert _score_group_valid(0, 0, Decimal("0"), 8) is False
    assert _score_group_valid(4, 4, Decimal("8"), 8) is False
