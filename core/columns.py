"""栏目主数据服务：RundownCol 与 Tag(kind=4 栏目) 同源维护。

- 栏目是长期节目栏目（如「综合新闻」）；稿件原有的 kind=3「专栏」仍用于
  短期集中报道，两者互不替代。
- 所有栏目新增/改名/删除都通过本模块，保证 RundownCol 与 Tag(kind=4)
  一一对应；编排页与栏目字典页只读同一份栏目列表。
"""

from __future__ import annotations

from django.db import transaction

from core.models import RundownCol, Tag

DEFAULT_COLOR = "#E5ECF9"


def ensure_column_tag(col: RundownCol, *, name: str | None = None,
                      color: str | None = None) -> Tag:
    """确保栏目有对应的 Tag(kind=4)，并同步名称/颜色。"""
    target_name = (name if name is not None else col.name or "").strip()[:50]
    target_color = color or (col.tag.color if col.tag_id and col.tag else DEFAULT_COLOR)
    tag = col.tag
    if tag is None:
        tag = Tag.objects.filter(name=target_name, kind=Tag.KIND_COLUMN).first()
    if tag is None:
        tag = Tag.objects.create(
            name=target_name, kind=Tag.KIND_COLUMN, color=target_color
        )
    else:
        # 改名目标已有另一个栏目（kind=4）标签时合并到该标签，避免触发
        # (name, kind) 唯一约束；旧标签若仍被稿件引用则保留。
        if tag.name != target_name or tag.kind != Tag.KIND_COLUMN:
            other = (
                Tag.objects.filter(name=target_name, kind=Tag.KIND_COLUMN)
                .exclude(pk=tag.pk)
                .first()
            )
            if other is not None:
                old_tag = tag
                tag = other
                from core.models import DocTag

                if not DocTag.objects.filter(tag_id=old_tag.id).exists():
                    old_tag.delete()
        changed = []
        if tag.name != target_name:
            tag.name = target_name
            changed.append("name")
        if tag.kind != Tag.KIND_COLUMN:
            tag.kind = Tag.KIND_COLUMN
            changed.append("kind")
        if color and tag.color != color:
            tag.color = color
            changed.append("color")
        if changed:
            tag.save(update_fields=changed)
    if col.tag_id != tag.id:
        col.tag = tag
        col.save(update_fields=["tag"])
    return tag


@transaction.atomic
def ensure_column(name: str, *, template_code: str | None = None,
                  sortno: int = 0,
                  color: str | None = None) -> tuple[RundownCol, bool]:
    """按名称获取或创建栏目，并保证 Tag(kind=4) 同源。

    ``template_code`` 传入字符串（含空串）时会同步覆盖默认方案；
    传 None 表示不修改已有栏目的默认方案。
    """
    clean = (name or "").strip()[:50]
    if not clean:
        raise ValueError("栏目名称不能为空")
    col, created = RundownCol.objects.get_or_create(
        name=clean,
        defaults={"sortno": sortno, "template_code": template_code or ""},
    )
    if not created and template_code is not None and col.template_code != template_code:
        col.template_code = template_code
        col.save(update_fields=["template_code"])
    if template_code is not None:
        from core import output_bindings

        output_bindings.set_column_binding(col, col.template_code or "")
    ensure_column_tag(col, name=clean, color=color)
    return col, created


@transaction.atomic
def save_column(col: RundownCol, *, name: str, sortno: int = 0,
                template_code: str = "", color: str | None = None) -> RundownCol:
    """改名/改排序/改默认方案，并同步 Tag(kind=4)。"""
    clean = (name or "").strip()[:50]
    if not clean:
        raise ValueError("栏目名称不能为空")
    if RundownCol.objects.filter(name=clean).exclude(pk=col.pk).exists():
        raise ValueError("栏目名称已存在")
    old_name = col.name
    col.name = clean
    col.sortno = sortno
    col.template_code = template_code or ""
    col.save(update_fields=["name", "sortno", "template_code"])
    from core import output_bindings

    output_bindings.set_column_binding(col, col.template_code or "")
    ensure_column_tag(col, name=clean, color=color)
    if old_name != clean:
        # 历史业务表按名称保存栏目，改名时同步已建串联单/条目引用
        from core.models import Rundown, RundownItem

        Rundown.objects.filter(colname=old_name).update(colname=clean)
        RundownItem.objects.filter(colname=old_name).update(colname=clean)
    return col


REF_MESSAGES = {
    "items": "节目单条目",
    "rundowns": "节目单默认栏目",
    "docs": "稿件分类",
    "bindings": "输出绑定",
}


def active_columns():
    """启用中的栏目，按 sortno 排序（编排/筛选/字典下拉用）。"""
    return RundownCol.objects.filter(enabled=True).order_by("sortno", "id")


def resolve_column(name: str) -> RundownCol | None:
    clean = (name or "").strip()[:50]
    if not clean:
        return None
    return RundownCol.objects.filter(name=clean).first()


def get_or_create_column(name: str) -> RundownCol | None:
    clean = (name or "").strip()[:50]
    if not clean:
        return None
    col = resolve_column(clean)
    if col is None:
        col, _ = ensure_column(clean)
    return col


def item_column_map(item_ids) -> dict[int, dict]:
    """批量取条目的有效栏目：{item_id: {"primary": 名, "columns": [主, 附...]}}。

    优先读 RundownItemColumn；无关联时回退旧字符串 item.colname（兼容未迁移
    数据/旧读路径）。返回的 primary 可能为 ""。
    """
    from core.models import RundownItem, RundownItemColumn

    ids = [int(i) for i in (item_ids or []) if i]
    if not ids:
        return {}
    result: dict[int, dict] = {}
    for link in (
        RundownItemColumn.objects.filter(item_id__in=ids)
        .select_related("column")
        .order_by("item_id", "-is_primary", "sortno", "id")
    ):
        entry = result.setdefault(link.item_id, {"primary": "", "columns": []})
        name = link.column.name
        entry["columns"].append(name)
        if link.is_primary and not entry["primary"]:
            entry["primary"] = name
    # 无关联的旧数据回退字符串列
    missing = [i for i in ids if i not in result]
    if missing:
        for pk, colname in RundownItem.objects.filter(id__in=missing).values_list("id", "colname"):
            colname = (colname or "").strip()
            result[pk] = {"primary": colname, "columns": [colname] if colname else []}
    for entry in result.values():
        if not entry["primary"] and entry["columns"]:
            entry["primary"] = entry["columns"][0]
    return result


def item_columns(item) -> list[str]:
    return list(item_column_map([item.id]).get(item.id, {}).get("columns", []))


def item_primary_column(item) -> str:
    return item_column_map([item.id]).get(item.id, {}).get("primary", "")


def set_item_columns(item, names, primary: str | None = None) -> str:
    """设置条目的栏目（主栏目 + 附加栏目），并同步旧 `item.colname` 镜像。

    - `names` 可含空/重复；`primary` 指定主栏目（缺省取 names 首项）；
    - 删除旧关联后重建（条目的栏目集合是整体提交的，避免逐项 diff 漏删）；
    - 返回写入的主栏目名。
    """
    from core.models import RundownItemColumn

    cleaned: list[str] = []
    for raw in names or []:
        name = (raw or "").strip()[:50]
        if name and name not in cleaned:
            cleaned.append(name)
    top = (primary or "").strip()[:50]
    if top:
        cleaned = [top] + [n for n in cleaned if n != top]
    cols = []
    for name in cleaned:
        col = get_or_create_column(name)
        if col is not None:
            cols.append(col)
    with transaction.atomic():
        RundownItemColumn.objects.filter(item_id=item.id).delete()
        for index, col in enumerate(cols):
            RundownItemColumn.objects.create(
                item_id=item.id, column=col, is_primary=(index == 0), sortno=index,
            )
        mirror = cols[0].name if cols else ""
        if (item.colname or "") != mirror:
            item.colname = mirror
            item.save(update_fields=["colname"])
    return mirror


def set_rundown_default(rundown, name: str) -> str:
    """设置整单默认栏目（default_column + 旧 colname 镜像），不改已有条目。"""
    from core.models import Rundown

    clean = (name or "").strip()[:50]
    col = get_or_create_column(clean) if clean else None
    mirror = col.name if col is not None else ""
    rd_id = getattr(rundown, "id", rundown)
    Rundown.objects.filter(pk=rd_id).update(default_column=col, colname=mirror)
    return mirror


def apply_column_to_items(rundown, name: str) -> int:
    """把栏目显式应用到整单全部条目（替换每个条目的栏目关联）。"""
    from core.models import RundownItem

    clean = (name or "").strip()[:50]
    col = get_or_create_column(clean) if clean else None
    rd_id = getattr(rundown, "id", rundown)
    item_ids = list(RundownItem.objects.filter(rundown_id=rd_id).values_list("id", flat=True))
    if not item_ids:
        return 0
    from core.models import RundownItemColumn

    with transaction.atomic():
        RundownItemColumn.objects.filter(item_id__in=item_ids).delete()
        if col is not None:
            RundownItemColumn.objects.bulk_create([
                RundownItemColumn(item_id=i, column=col, is_primary=True, sortno=0)
                for i in item_ids
            ])
        RundownItem.objects.filter(id__in=item_ids).update(colname=(col.name if col else ""))
    return len(item_ids)


def column_usage() -> dict[str, dict]:
    """栏目使用统计：{栏目名: {"items": 条目数, "rundowns": 节目单数, "docs": 稿件分类数}}。

    - 条目/节目单按 RundownItemColumn 计（节目单数含默认栏目命中）；
    - 稿件按 DocTag → Tag(kind=4) 计（稿件分类栏目，与播出选用分开统计）。
    """
    from collections import defaultdict

    from django.db.models import Count

    from core.models import DocTag, Rundown, RundownItemColumn

    usage: dict[str, dict] = defaultdict(
        lambda: {"items": 0, "rundowns": 0, "docs": 0}
    )
    item_counts = (
        RundownItemColumn.objects.values("column__name")
        .annotate(n=Count("item_id", distinct=True))
    )
    for row in item_counts:
        usage[row["column__name"]]["items"] = int(row["n"])
    rd_sets: dict[str, set] = defaultdict(set)
    for col_name, rd_id in RundownItemColumn.objects.values_list(
        "column__name", "item__rundown_id"
    ):
        rd_sets[col_name].add(rd_id)
    for rd_name, rd_id in Rundown.objects.exclude(default_column__isnull=True).values_list(
        "default_column__name", "id"
    ):
        rd_sets[rd_name].add(rd_id)
    for col_name, set_ids in rd_sets.items():
        usage[col_name]["rundowns"] = len(set_ids)
    doc_counts = (
        DocTag.objects.filter(tag__kind=4)
        .values("tag__name")
        .annotate(n=Count("doc_id", distinct=True))
    )
    for row in doc_counts:
        usage[row["tag__name"]]["docs"] = int(row["n"])
    return dict(usage)


def column_references(col: RundownCol) -> dict[str, int]:
    """统计栏目被哪些业务引用（删除前检查）。"""
    from core.models import DocTag, OutputBinding, Rundown, RundownItemColumn

    return {
        "items": RundownItemColumn.objects.filter(column_id=col.id).count(),
        "rundowns": Rundown.objects.filter(default_column_id=col.id).count()
        + Rundown.objects.filter(colname=col.name).exclude(default_column_id=col.id).count(),
        "docs": DocTag.objects.filter(tag_id=col.tag_id).count() if col.tag_id else 0,
        "bindings": OutputBinding.objects.filter(column_id=col.id).count(),
    }


def rundown_column_q(name: str):
    """节目单栏目筛选 Q：默认栏目 ∪ 条目栏目（含旧字符串回退，避免漏筛多栏目单）。"""
    from django.db.models import Q

    from core.models import RundownItem, RundownItemColumn

    clean = (name or "").strip()[:50]
    linked = RundownItemColumn.objects.filter(column__name=clean).values(
        "item__rundown_id"
    )
    legacy = RundownItem.objects.filter(colname=clean).values("rundown_id")
    return (
        Q(default_column__name=clean)
        | Q(colname=clean)
        | Q(pk__in=linked)
        | Q(pk__in=legacy)
    )


def rundown_columns_map(rundown_ids) -> dict[int, list[str]]:
    """每份节目单的栏目名列表（默认栏目在前，随后条目栏目去重）。

    用于列表「主栏目 + N」、导出/API 的 columns 字段。
    """
    from core.models import Rundown, RundownItem, RundownItemColumn

    ids = [int(i) for i in (rundown_ids or []) if i]
    if not ids:
        return {}
    result: dict[int, list[str]] = {i: [] for i in ids}

    def add(rd_id: int, name: str) -> None:
        name = (name or "").strip()
        if name and name not in result[rd_id]:
            result[rd_id].append(name)

    for rd_id, default_name, mirror in Rundown.objects.filter(id__in=ids).values_list(
        "id", "default_column__name", "colname"
    ):
        add(rd_id, default_name or mirror)
    linked_items: set[int] = set()
    for item_id, rd_id, col_name in RundownItemColumn.objects.filter(
        item__rundown_id__in=ids
    ).values_list("item_id", "item__rundown_id", "column__name"):
        linked_items.add(item_id)
        add(rd_id, col_name)
    # 旧数据无关联行：回退条目字符串 colname
    for item_id, rd_id, col_name in RundownItem.objects.filter(
        rundown_id__in=ids
    ).exclude(colname="").values_list("id", "rundown_id", "colname"):
        if item_id not in linked_items:
            add(rd_id, col_name)
    return result


@transaction.atomic
def delete_column(col: RundownCol) -> str:
    """删除栏目字典项。

    有引用时转而停用（enabled=False，保留 Tag 供历史稿件/节目单展示）；
    完全未被引用才物理删除，并清理没有稿件引用的同名 Tag(kind=4)。
    返回 "disabled" 或 "deleted"。
    """
    from core.models import DocTag

    refs = column_references(col)
    if any(refs.values()):
        col.enabled = False
        col.save(update_fields=["enabled"])
        return "disabled"
    tag = col.tag
    col.delete()
    if tag is not None and not DocTag.objects.filter(tag_id=tag.id).exists():
        tag.delete()
    return "deleted"


def disable_column(col: RundownCol) -> None:
    """停用栏目（保留主数据与关联，编排页不再作为可选项出现）。"""
    if col.enabled:
        col.enabled = False
        col.save(update_fields=["enabled"])


def enable_column(col: RundownCol) -> None:
    if not col.enabled:
        col.enabled = True
        col.save(update_fields=["enabled"])
