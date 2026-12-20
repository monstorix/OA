"""权限目录与权限页界面配置契约：纯逻辑，默认套件即可拦截退化。"""

from __future__ import annotations

import pytest

from core import permissions as perms_cat
from core.permission_ui import UI_BLOCKS, build_permission_blocks, select_perms_from_post

pytestmark = pytest.mark.unit


def test_permission_ui_covers_catalog_without_duplicates_or_orphans():
    control_sets: list[set[str]] = []
    for block in UI_BLOCKS:
        for item in block["items"]:
            if item["kind"] == "select":
                control_sets.append({
                    key for option in item["options"] for key in option["perms"]
                })
            else:
                control_sets.append({item["key"]})
    covered = [key for keys in control_sets for key in keys]
    assert len(covered) == len(set(covered)), "同一权限键被多个控件重复管理"
    assert set(covered) == set(perms_cat.ALL_PERMS), (
        "界面未覆盖全部权限键：%s" % sorted(set(perms_cat.ALL_PERMS) ^ set(covered))
    )


def test_permission_blocks_use_mixed_controls_and_select_mapping():
    blocks = build_permission_blocks(set(), set(perms_cat.ALL_PERMS))
    titles = [block["title"] for block in blocks]
    assert len(titles) == len(set(titles))
    kinds = {
        item["kind"]
        for block in blocks
        for item in block["items"]
    }
    assert kinds == {"switch", "select"}, "应混合使用开关与下拉，而不是全部复选框"

    # 下拉选中态：any 覆盖 own；all 覆盖 group
    active = {"docs.edit.own", "docs.edit.any", "search.scope.group", "search.scope.all"}
    picked = build_permission_blocks(active, set(perms_cat.ALL_PERMS))
    item_map = {
        (item.get("key") or item.get("field")): item
        for block in picked
        for item in block["items"]
    }
    edit = item_map["choice_docs_edit"]
    assert next(o["value"] for o in edit["options"] if o["selected"]) == "any"
    scope = item_map["choice_search_scope"]
    assert next(o["value"] for o in scope["options"] if o["selected"]) == "all"

    # 下拉选项 → perm 集合收集；未提交的下拉保持兼容（旧 perm 列表）
    class Post(dict):
        pass

    post = Post({"choice_docs_edit": "any", "choice_scores": "edit",
                 "choice_rundown": "use"})
    assert select_perms_from_post(post) == {
        "docs.edit.own", "docs.edit.any",
        "scores.view", "scores.edit",
        "rundown.use",
    }
    assert select_perms_from_post(Post({"perm": ["docs.view"]})) == set()


def test_permission_blocks_include_nav_icons_and_counts():
    blocks = build_permission_blocks(
        {"docs.view", "docs.edit.any"}, set(perms_cat.ALL_PERMS)
    )
    assert all(block["icon"].startswith("bi-") for block in blocks)
    docs = next(block for block in blocks if block["key"] == "docs")
    assert docs["selected_count"] == 2
    assert docs["total_count"] == 11
    assert sum(block["selected_count"] for block in blocks) == 2
    assert sum(block["total_count"] for block in blocks) == len(perms_cat.ALL_PERMS)


def test_permission_copy_avoids_internal_wording():
    """权限页文案面向管理员，不照搬内部实现/评审表述。"""
    texts: list[str] = []
    for block in UI_BLOCKS:
        texts.append(block["title"])
        for item in block["items"]:
            texts.append(item["label"])
            texts.append(item.get("hint", ""))
            if item["kind"] == "select":
                texts.extend(option["label"] for option in item["options"])
    joined = "\n".join(texts)
    for phrase in ("附属设施", "权限位", "本组=", "仍需匹配", "包含查看", "兼容历史配置"):
        assert phrase not in joined, "权限文案含内部表述：%s" % phrase
