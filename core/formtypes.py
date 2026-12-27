"""表单类型注册表。

把「单据类型」收敛为数据库可维护的 FormType；每个类型绑定一个现有数据源。
输出层只关心数据源，不关心类型显示名，因此这里是唯一的「类型 → 数据源」映射。

数据量很小，不做缓存；表异常时回退内置三类，保证打印链路不中断。
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import OperationalError, ProgrammingError

from core.output.html import DEFAULT_TXT_HEAD, DEFAULT_TXT_ITEM

SOURCES = {
    "rundown": "节目单数据",
    "docform": "稿件集合数据",
    "doc": "单篇稿件数据",
}
SOURCE_FORMATS = {
    "rundown": ("docx", "xlsx"),
    "docform": ("docx", "xlsx"),
    "doc": ("docx",),
}

DEFAULT_TITLE_PREFIX = "{type}{col}"
DEFAULT_TEXT_HEAD = DEFAULT_TXT_HEAD
DEFAULT_TEXT_ITEM = DEFAULT_TXT_ITEM


@dataclass(frozen=True)
class TypeInfo:
    code: str
    name: str
    source: str
    icon: str = "bi-file-earmark-text"
    sortno: int = 0
    enabled: bool = True
    remark: str = ""
    title_prefix: str = DEFAULT_TITLE_PREFIX
    text_head: str = DEFAULT_TEXT_HEAD
    text_item: str = DEFAULT_TEXT_ITEM


STANDARD_TYPES = (
    TypeInfo("rundown", "节目单", "rundown", "bi-list-ol", 0, True, "节目单打印与导出；绑定节目单数据"),
    TypeInfo("docform", "稿件集合（审播单）", "docform", "bi-clipboard-check", 1, True,
             "供手签的稿件集合；绑定稿件集合数据"),
    TypeInfo("doc", "稿件", "doc", "bi-file-earmark-text", 2, True, "单篇稿件打印；绑定单篇稿件数据"),
)


def _query():
    """读取 FormType；未迁移或表不可用时返回内置定义。"""
    try:
        from core.models import FormType

        return list(FormType.objects.all().order_by("sortno", "id"))
    except (OperationalError, ProgrammingError):
        return list(STANDARD_TYPES)


def all_types() -> list:
    return _query()


def enabled_types() -> list:
    return [item for item in _query() if item.enabled]


def type_by_code(code: str) -> object | None:
    text = (code or "").strip()
    if not text:
        return None
    for item in _query():
        if item.code == text:
            return item
    return None


def source_of(code: str, default: str = "rundown") -> str:
    item = type_by_code(code)
    if item is not None:
        return item.source
    return default if default in SOURCES else "rundown"


def title_prefix_for(code: str) -> str:
    """表单类型的标题前缀；持久化值优先，缺省用 ``{type}{col}``。"""
    item = type_by_code(code)
    return (getattr(item, "title_prefix", "") or DEFAULT_TITLE_PREFIX)


def text_patterns_for(code: str) -> tuple[str, str]:
    """复制节目单的头部/条目模板；留空回退默认。"""
    item = type_by_code(code)
    head = getattr(item, "text_head", "") or DEFAULT_TEXT_HEAD
    line = getattr(item, "text_item", "") or DEFAULT_TEXT_ITEM
    return head, line


def source_kinds(source: str, enabled_only: bool = True) -> list[str]:
    """同一数据源下的候选模板 kind，按类型排序；为空时回退标准 code。"""
    rows = [
        item for item in _query()
        if item.source == source and (item.enabled or not enabled_only)
    ]
    codes = [item.code for item in rows]
    return codes or [source]


def type_name_map() -> dict[str, str]:
    return {item.code: item.name for item in _query()}


def formats_for_source(source: str) -> tuple[str, ...]:
    return SOURCE_FORMATS.get(source, ("docx",))


def supports_xlsx(source: str) -> bool:
    return "xlsx" in formats_for_source(source)


def source_label(source: str) -> str:
    return SOURCES.get(source, source)
