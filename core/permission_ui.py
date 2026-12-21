"""权限设置页的功能化界面配置（仅用于展示/表单，不影响 CATALOG 位次）。

同一功能的读写权限合并为一行：布尔能力用 BS6 `.switch`，可分级能力用下拉
（如「编辑稿件：不可编辑 / 仅本人 / 任意」「串联单：查看 / 编排」）。
所有有效权限键（ALL_PERMS，已退役的兼容位除外）必须恰好被覆盖一次，
保存时由视图按控件结果汇总回 `perm` 集合。
"""

from __future__ import annotations

from core import permissions as perms_cat


def _select(field: str, label: str, hint: str, options: tuple[dict, ...]) -> dict:
    return {
        "kind": "select",
        "field": field,
        "label": label,
        "hint": hint,
        "options": options,
    }


def _option(value: str, label: str, perms: tuple[str, ...], when: str = "") -> dict:
    return {"value": value, "label": label, "perms": perms, "when": when}


UI_BLOCKS: tuple[dict, ...] = (
    {
        "key": "docs",
        "title": "稿件与审稿",
        "icon": "bi-file-earmark-richtext",
        "items": (
            {"kind": "switch", "key": "docs.view", "label": "查看稿件库",
             "hint": "进入稿件库并查看可见范围内的稿件"},
            {"kind": "switch", "key": "docs.create", "label": "新建稿件"},
            _select(
                "choice_docs_edit", "编辑稿件", "可修改的稿件范围；「任意稿件」包含本人稿件",
                (
                    _option("none", "不可编辑", ()),
                    _option("own", "仅本人参与或上稿", ("docs.edit.own",), "docs.edit.own"),
                    _option("any", "任意稿件", ("docs.edit.own", "docs.edit.any"), "docs.edit.any"),
                ),
            ),
            {"kind": "switch", "key": "docs.review", "label": "审稿",
             "hint": "通过、不通过或复审；审核流程可限定处理身份组"},
            {"kind": "switch", "key": "docs.delete", "label": "删除稿件",
             "hint": "删除后进入回收站"},
            {"kind": "switch", "key": "docs.export", "label": "导出与打印",
             "hint": "打印、下载文档与导出审播单"},
            {"kind": "switch", "key": "docs.tag", "label": "批量挂接标签",
             "hint": "稿件库「归类」与标签库的规则补齐、清理重建"},
            _select(
                "choice_docs_recycle", "回收站",
                "查看、恢复或彻底删除已删除稿件",
                (
                    _option("none", "不可访问", ()),
                    _option("view", "只读查看", ("docs.recycle.view",), "docs.recycle.view"),
                    _option(
                        "manage", "查看、恢复与彻底删除",
                        ("docs.recycle.view", "docs.recycle.restore"),
                        "docs.recycle.restore",
                    ),
                ),
            ),
            {"kind": "switch", "key": "docs.archive.manage", "label": "存储池归档",
             "hint": "按记者或日期批量移入冷备池或还原"},
        ),
    },
    {
        "key": "search_scores",
        "title": "检索与计分",
        "icon": "bi-search",
        "items": (
            {"kind": "switch", "key": "search.use", "label": "稿件检索"},
            _select(
                "choice_search_scope", "可阅读范围",
                "决定可阅读的稿件范围（检索、扩展接口、计分共用）；稿件库默认仅显示本人稿件，可在筛选器中切换为本组或全部可阅读稿件。",
                (
                    _option("own", "仅本人参与或上稿", ()),
                    _option("group", "本组同事", ("search.scope.group",), "search.scope.group"),
                    _option(
                        "all", "全部稿件",
                        ("search.scope.group", "search.scope.all"),
                        "search.scope.all",
                    ),
                ),
            ),
            _select(
                "choice_scores", "稿件计分", "「查看与编辑」含月报导出",
                (
                    _option("none", "不可用", ()),
                    _option("view", "只读查看", ("scores.view",), "scores.view"),
                    _option("edit", "查看与编辑", ("scores.view", "scores.edit"), "scores.edit"),
                ),
            ),
        ),
    },
    {
        "key": "forms",
        "title": "审播单与串联单",
        "icon": "bi-clipboard2-check",
        "items": (
            {"kind": "switch", "key": "docform.use", "label": "审播单输出",
             "hint": "审播单拣选、打印与导出"},
            _select(
                "choice_rundown", "串联单", "「可编排与删除」同时具备查看、打印与导出",
                (
                    _option("none", "不可用", ()),
                    _option("use", "查看、打印与导出", ("rundown.use",), "rundown.use"),
                    _option(
                        "edit", "可编排与删除",
                        ("rundown.use", "rundown.edit"),
                        "rundown.edit",
                    ),
                ),
            ),
        ),
    },
    {
        "key": "resources",
        "title": "内容资源",
        "icon": "bi-tags",
        "items": (
            {"kind": "switch", "key": "tags.manage", "label": "标签库维护",
             "hint": "标签维护、智能归类、平台设置与清理重建；补齐旧稿或重建还需「批量挂接标签」"},
            {"kind": "switch", "key": "templates.manage", "label": "模板工作台",
             "hint": "表单类型、文件模板、令牌手册与栏目字典"},
        ),
    },
    {
        "key": "system",
        "title": "系统管理",
        "icon": "bi-gear",
        "items": (
            {"kind": "switch", "key": "sysinfo.view", "label": "管理概览",
             "hint": "进入管理概览、系统日志与运行环境信息"},
            {"kind": "switch", "key": "users.manage", "label": "账号管理",
             "hint": "新增、编辑、删除账号，以及按账号批量归档或还原稿件"},
            {"kind": "switch", "key": "roles.manage", "label": "权限设置",
             "hint": "身份组、权限配置与按用户指派"},
            {"kind": "switch", "key": "review.manage", "label": "审核流程配置",
             "hint": "审核流程、阶段身份组绑定与常用意见"},
            {"kind": "switch", "key": "site.manage", "label": "站点设置",
             "hint": "站点名称、稿件满分、Logo、登录页背景与配色主题"},
            {"kind": "switch", "key": "api.manage", "label": "API 与授权管理",
             "hint": "服务令牌、OAuth 应用、授权与接口说明管理"},
            {"kind": "switch", "key": "migrate.run", "label": "迁移体检（已停用）",
             "hint": "该功能已下线，保留此项仅为兼容旧配置"},
        ),
    },
)


def _select_value(options: tuple[dict, ...], active: set[str]) -> str:
    selected = options[0]["value"]
    for option in options[1:]:
        when = option.get("when")
        if when and when in active:
            selected = option["value"]
    return selected


def build_permission_blocks(checked: set[str], actor_perms: set[str]) -> list[dict]:
    """按 UI_BLOCKS 生成权限矩阵上下文；包含开关与下拉两种控件。"""
    blocks: list[dict] = []
    for block in UI_BLOCKS:
        items: list[dict] = []
        block_perms: set[str] = set()
        for raw in block["items"]:
            if raw["kind"] == "select":
                options = tuple(raw["options"])
                selected = _select_value(options, checked)
                for option in options:
                    block_perms.update(option["perms"])
                items.append({
                    "kind": "select",
                    "field": raw["field"],
                    "label": raw["label"],
                    "hint": raw.get("hint", ""),
                    "options": [
                        {
                            "value": option["value"],
                            "label": option["label"],
                            "selected": option["value"] == selected,
                            "allowed": set(option["perms"]) <= actor_perms,
                        }
                        for option in options
                    ],
                })
            else:
                key = raw["key"]
                block_perms.add(key)
                items.append({
                    "kind": "switch",
                    "key": key,
                    "label": raw["label"],
                    "hint": raw.get("hint", ""),
                    "checked": key in checked,
                    "disabled": key not in actor_perms,
                })
        blocks.append({
            "key": block["key"],
            "title": block["title"],
            "icon": block.get("icon", "bi-circle"),
            "selected_count": len(block_perms & checked),
            "total_count": len(block_perms),
            "items": items,
        })
    return blocks


def select_perms_from_post(post) -> set[str]:
    """从下拉控件收集被选中的权限键（未提交的相关字段保持旧 perm 列表兼容）。"""
    if post is None or not hasattr(post, "get"):
        return set()
    result: set[str] = set()
    for block in UI_BLOCKS:
        for item in block["items"]:
            if item["kind"] != "select":
                continue
            if item["field"] not in post:
                continue
            value = str(post.get(item["field"]) or "").strip()
            for option in item["options"]:
                if option["value"] == value:
                    result.update(option["perms"])
                    break
    return result


def ui_covered_perms() -> set[str]:
    """界面配置覆盖的全部权限键（供契约测试校验无遗漏/无重复）。"""
    keys: list[str] = []
    for block in UI_BLOCKS:
        for item in block["items"]:
            if item["kind"] == "select":
                options = item["options"]
                for option in options:
                    keys.extend(option["perms"])
                # 每个下拉只由一组选项值表示，取全部选项的权限并集即可检查覆盖
            else:
                keys.append(item["key"])
    return set(keys)


assert ui_covered_perms() == set(perms_cat.ALL_PERMS), (
    "permission_ui 控件未覆盖全部 CATALOG 权限键：%s"
    % sorted(set(perms_cat.ALL_PERMS) - ui_covered_perms())
)
