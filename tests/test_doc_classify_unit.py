"""归类引擎单元测试（不连库）：关键词、排除词、语义信号、优先级与冲突消解。"""

from __future__ import annotations

import pytest

from core import doc_classify as cls
from core.models import Platform, Tag, TagRule

pytestmark = pytest.mark.unit


def _tag(tag_id: int, name: str, kind: int) -> Tag:
    return Tag(id=tag_id, name=name, kind=kind)


def _platform(code: str, name: str, legacy_type: int, doctype_label: str) -> Platform:
    return Platform(
        code=code, name=name, legacy_type=legacy_type,
        color="#FFFFFF", icon="bi-tv", enabled=True,
        doctype_label=doctype_label,
    )


def _rule(rule_id: int, **kwargs) -> TagRule:
    rule = TagRule(id=rule_id, **kwargs)
    return rule


def test_split_keywords_and_compact():
    assert cls.split_keywords("视频\n新媒体, 视频；抖音") == ["视频", "新媒体", "抖音"]
    assert cls.compact(" 新 媒 体\t") == "新媒体"


def test_keyword_scope_and_exclude_veto():
    rule = _rule(
        1, target_kind="tag", tag=_tag(2, "采访报道", 2),
        keywords="视频\n同期", keyword_scope="title", keyword_mode="any",
    )
    # 标题命中才算，正文命中不算
    assert cls.suggest_document("短视频上线", "<p>同期声</p>", [rule])["type"]
    assert cls.suggest_document("普通标题", "<p>视频与同期</p>", [rule])["type"] is None

    # 排除词在正文出现也否决
    rule.exclude_keywords = "转载"
    assert cls.suggest_document("短视频上线", "<p>本文转载</p>", [rule])["type"] is None


def test_keyword_all_mode_and_min_hits():
    rule = _rule(
        1, target_kind="tag", tag=_tag(3, "专栏A", 3),
        keywords="农业\n丰收", keyword_mode="all", keyword_scope="both",
    )
    assert len(cls.suggest_document("农业丰收季", "", [rule])["columns"]) == 1
    assert cls.suggest_document("农业新闻", "", [rule])["columns"] == []

    rule2 = _rule(
        2, target_kind="tag", tag=_tag(4, "专栏B", 3),
        keywords="农业\n丰收\n乡村", keyword_mode="any", min_keyword_hits=2,
    )
    assert cls.suggest_document("农业丰收", "", [rule2])["columns"]
    assert cls.suggest_document("农业新闻", "", [rule2])["columns"] == []


def test_signal_combination_and_any_all_modes():
    content = "<p>【同期声】现场采访</p><p>【现场声】机器轰鸣</p>"
    rule_sync = _rule(
        1, target_kind="tag", tag=_tag(5, "采访报道", 2), min_sync=1, signal_mode="all",
    )
    sug = cls.suggest_document("现场报道", content, [rule_sync])
    assert sug["type"]["tag_id"] == 5
    assert "同期声" in sug["type"]["reason"]

    rule_both = _rule(
        2, target_kind="tag", tag=_tag(5, "采访报道", 2),
        min_sync=1, min_scene=2, signal_mode="any",
    )
    assert cls.suggest_document("现场报道", content, [rule_both])["type"]["tag_id"] == 5
    rule_all = _rule(
        3, target_kind="tag", tag=_tag(5, "采访报道", 2),
        min_sync=1, min_scene=2, signal_mode="all",
    )
    assert cls.suggest_document("现场报道", content, [rule_all])["type"] is None


def test_priority_and_conflict_resolution():
    video_platform = _rule(
        1, target_kind="platform",
        platform=_platform("newmedia", "新媒", 1, "新媒体稿件"),
        keywords="视频", priority=10,
    )
    generic_platform = _rule(
        2, target_kind="platform",
        platform=_platform("standard", "标准", 0, "标准稿件"),
        keywords="新闻", priority=1,
    )
    type_low = _rule(
        3, target_kind="tag", tag=_tag(10, "一般栏目", 2), keywords="视频", priority=1,
    )
    type_high = _rule(
        4, target_kind="tag", tag=_tag(11, "新媒栏目", 2), keywords="视频", priority=20,
    )
    col = _rule(
        5, target_kind="tag", tag=_tag(12, "短视频", 3), keywords="视频", priority=5,
    )
    sug = cls.suggest_document(
        "新闻视频上线", "",
        [video_platform, generic_platform, type_low, type_high, col],
    )
    assert sug["platform"]["code"] == "newmedia"
    assert sug["platform"]["value"] == 1
    assert sug["platform"]["label"] == "新媒"
    assert sug["platform"]["doctype_label"] == "新媒体稿件"
    assert sug["type"]["tag_id"] == 11
    assert [item["tag_id"] for item in sug["columns"]] == [12]


def test_disabled_platform_rule_is_ignored():
    disabled = _platform("wechat", "微信", 2, "微信稿件")
    disabled.enabled = False
    rule = _rule(
        1, target_kind="platform", platform=disabled, keywords="微信", priority=10,
    )
    assert cls.suggest_document("微信头条", "", [rule])["platform"] is None


def test_condition_mode_any_between_keywords_and_signals():
    content = "<p>【同期声】现场采访</p>"
    rule = _rule(
        1, target_kind="tag", tag=_tag(7, "采访报道", 2),
        keywords="视频", min_sync=1, condition_mode="any",
    )
    assert cls.suggest_document("普通标题", content, [rule])["type"]["tag_id"] == 7
    rule_all = _rule(
        2, target_kind="tag", tag=_tag(7, "采访报道", 2),
        keywords="视频", min_sync=1, condition_mode="all",
    )
    assert cls.suggest_document("普通标题", content, [rule_all])["type"] is None
    assert cls.suggest_document("视频标题", content, [rule_all])["type"]["tag_id"] == 7


def test_no_conditions_never_matches():
    rule = _rule(1, target_kind="tag", tag=_tag(9, "空规则", 2))
    sug = cls.suggest_document("任意标题", "任意正文", [rule])
    assert sug == {"platform": None, "type": None, "columns": []}
