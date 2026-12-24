"""署名记者识别单元测试（不连库）：多种署名格式、长名优先与合并忽略。"""

from __future__ import annotations

import pytest

from core import reporter_match as rm

pytestmark = pytest.mark.unit


CANDIDATES = [
    {"id": 1, "name": "张三"},
    {"id": 2, "name": "李四"},
    {"id": 3, "name": "王五"},
    {"id": 4, "name": "张三丰"},
]


def _ids(title, content="", candidates=CANDIDATES):
    return [item["id"] for item in rm.detect_reporters(title, content, candidates=candidates)]


def test_direct_and_prefixed_signature_formats():
    # 直接按顺序署名
    assert _ids("张三 李四", "<p>正文</p>") == [1, 2]
    # 记者/ 与顿号/冒号、本台记者等不同机构习惯
    assert _ids("记者/张三、李四", "<p>正文</p>") == [1, 2]
    assert _ids("记者：张三，李四", "<p>正文</p>") == [1, 2]
    assert _ids("本台记者 张三 李四 报道", "<p>正文</p>") == [1, 2]
    # 正文署名、HTML 标签把姓名拆开时也应识别
    assert _ids("普通标题", "<p>记者/张<b>三</b></p><p>通讯员/王五</p>") == [1, 3]
    # 没有分隔符的连写署名也兼容
    assert _ids("记者张三李四", "<p>正文</p>") == [1, 2]


def test_longest_name_wins_and_preserves_first_seen_order():
    assert _ids("记者/张三丰", "<p>正文</p>") == [4]
    assert _ids("记者/张三丰、张三、李四", "<p>正文</p>") == [4, 1, 2]
    assert _ids("记者/张三", "<p>摄影/李四，见习记者/张三丰</p>") == [1, 2, 4]


def test_sources_hits_and_reason():
    rows = rm.detect_reporters(
        "记者/张三",
        "<p>记者/张三、李四</p><p>张三</p>",
        candidates=CANDIDATES,
    )
    by_id = {row["id"]: row for row in rows}
    assert [row["id"] for row in rows] == [1, 2]
    assert by_id[1]["sources"] == ["标题", "正文"]
    assert by_id[1]["hits"] == 3
    assert "标题、正文" in by_id[1]["reason"]
    assert by_id[2]["hits"] == 1


def test_ascii_boundary_case_and_short_name_filter():
    candidates = [
        {"id": 10, "name": "li"},
        {"id": 11, "name": "Admin"},
        {"id": 12, "name": "王"},
    ]
    assert rm.detect_reporters("link list", candidates=candidates) == []
    found = rm.detect_reporters("记者/LI 与 admin", candidates=candidates)
    assert [row["id"] for row in found] == [10, 11]
    # 单字用户名不参与匹配，避免正文里每个“王”都被当成记者
    assert rm.detect_reporters("王记者在现场", candidates=candidates) == []


def test_pick_main_reporter_only_for_unmodified_proxy_submission():
    # 登录账号是默认主记者且未出现在署名里：按署名顺序提升第一位
    assert rm.pick_main_reporter([1, 2], current_main=9, submitter_id=9) == 1
    # 自己也在署名里：保持现有主记者，不自动改派
    assert rm.pick_main_reporter([9, 1], current_main=9, submitter_id=9) == 0
    # 主记者已经是别人（编辑手动选择或历史数据）：不覆盖
    assert rm.pick_main_reporter([1, 2], current_main=3, submitter_id=9) == 0
    # 本次手动改派过主记者：尊重人工选择
    assert rm.pick_main_reporter(
        [1, 2], current_main=9, submitter_id=9, touched=True,
    ) == 0
    # 显式移除的识别项不参与主记者提升
    assert rm.pick_main_reporter(
        [1, 2], current_main=9, submitter_id=9, ignore_ids={1},
    ) == 2
    assert rm.pick_main_reporter(
        [1], current_main=9, submitter_id=9, ignore_ids={1},
    ) == 0
    assert rm.pick_main_reporter([], current_main=9, submitter_id=9) == 0


def test_remove_rep_id_keeps_other_order():
    assert rm.remove_rep_id("5,7,9", 7) == "5,9"
    assert rm.remove_rep_id("5", 5) == ""
    assert rm.remove_rep_id("", 5) == ""
    assert rm.remove_rep_id("5, 7, 7, 9", 7) == "5,9"


def test_merge_rep_list_respects_manual_choice_and_ignore():
    assert rm.parse_ids("1, 2 ,x,2,0,-3") == [1, 2]
    # 显式提交的 ID 保留，识别出的 ID 追加；被忽略的识别项不补
    assert rm.merge_rep_list("1,2", [2, 3, 4], ignore_ids={3}) == "1,2,4"
    # 即使被忽略，显式手动勾选的 ID 也不应被删掉
    assert rm.merge_rep_list("1,3", [2, 3], ignore_ids={3}) == "1,3,2"
    assert rm.merge_rep_list("", [4, 1]) == "4,1"
