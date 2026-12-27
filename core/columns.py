"""栏目主数据服务：RundownCol 与 Tag(kind=4 稿件栏目分类) 同源维护。

- 栏目是长期节目栏目（如「综合新闻」）；稿件原有的 kind=3「专栏」仍用于
  短期集中报道，两者互不替代。
- 一份节目单只归入一个栏目（``Rundown.column`` / ``colname`` 镜像），全部条目
  共用；条目不再单独选择或附加栏目。
- 所有栏目新增/改名/删除都通过本模块，保证 RundownCol 与 Tag(kind=4)
  一一对应；编排页与栏目字典页只读同一份栏目列表。
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import Q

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
    """改名/改排序/改默认方案，并同步 Tag(kind=4) 与旧字符串镜像。"""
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
        # 旧字符串镜像按名称保存，改名时同步已建节目单/条目；
        # 新外键 Rundown.column 指向栏目 id，无需修改。
        from core.models import Rundown, RundownItem

        Rundown.objects.filter(colname=old_name).update(colname=clean)
        RundownItem.objects.filter(colname=old_name).update(colname=clean)
    return col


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


def rundown_column_name(rundown) -> str:
    """节目单唯一栏目名：优先 column 外键，旧数据回退 colname 字符串镜像。"""
    col = (
        getattr(rundown, "column", None)
        if getattr(rundown, "column_id", None)
        else None
    )
    if col is not None:
        return (col.name or "").strip()
    return (getattr(rundown, "colname", "") or "").strip()


def set_rundown_column(rundown, name: str) -> str:
    """设置节目单整单栏目，并同步 colname 镜像与全部条目的旧字符串镜像。"""
    from core.models import Rundown, RundownItem

    clean = (name or "").strip()[:50]
    col = get_or_create_column(clean) if clean else None
    mirror = col.name if col is not None else ""
    rd_id = getattr(rundown, "id", rundown)
    with transaction.atomic():
        Rundown.objects.filter(pk=rd_id).update(column=col, colname=mirror)
        RundownItem.objects.filter(rundown_id=rd_id).update(colname=mirror)
    if hasattr(rundown, "column"):
        rundown.column = col
        rundown.column_id = col.id if col is not None else None
        rundown.colname = mirror
    return mirror


def column_usage() -> dict[str, dict]:
    """栏目使用统计：{栏目名: {"rundowns": 节目单数, "docs": 稿件分类数}}。

    - 节目单按 Rundown.column 外键计，未回填外键的旧数据回退 colname；
    - 稿件按 DocTag → Tag(kind=4) 计（稿件分类栏目，与播出选用分开统计）。
    """
    from collections import defaultdict

    from django.db.models import Count

    from core.models import DocTag, Rundown

    rundown_sets: dict[str, set[int]] = defaultdict(set)
    for rd_id, col_name in (
        Rundown.objects.exclude(column__isnull=True)
        .values_list("id", "column__name")
    ):
        clean = (col_name or "").strip()
        if clean:
            rundown_sets[clean].add(rd_id)
    for rd_id, col_name in (
        Rundown.objects.filter(column__isnull=True)
        .exclude(colname="")
        .values_list("id", "colname")
    ):
        clean = (col_name or "").strip()
        if clean:
            rundown_sets[clean].add(rd_id)
    usage: dict[str, dict] = defaultdict(lambda: {"rundowns": 0, "docs": 0})
    for name, ids in rundown_sets.items():
        usage[name]["rundowns"] = len(ids)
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
    from core.models import DocTag, OutputBinding, Rundown

    return {
        "rundowns": Rundown.objects.filter(column_id=col.id).count()
        + Rundown.objects.filter(
            column__isnull=True, colname=col.name
        ).count(),
        "docs": DocTag.objects.filter(tag_id=col.tag_id).count() if col.tag_id else 0,
        "bindings": OutputBinding.objects.filter(column_id=col.id).count(),
    }


def rundown_column_q(name: str):
    """节目单栏目筛选 Q：匹配整单 column 外键与旧 colname 镜像。"""
    clean = (name or "").strip()[:50]
    return Q(column__name=clean) | Q(colname=clean)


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
    """停用栏目（保留主数据与历史引用，编排页不再作为可选项出现）。"""
    if col.enabled:
        col.enabled = False
        col.save(update_fields=["enabled"])


def enable_column(col: RundownCol) -> None:
    if not col.enabled:
        col.enabled = True
        col.save(update_fields=["enabled"])
