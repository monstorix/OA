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


@transaction.atomic
def delete_column(col: RundownCol) -> None:
    """删除栏目字典项；若 Tag(kind=4) 已被稿件引用则保留标签本身。"""
    from core.models import DocTag

    tag = col.tag
    col.delete()
    if tag is not None and not DocTag.objects.filter(tag_id=tag.id).exists():
        tag.delete()
