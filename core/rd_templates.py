"""串联单模板方案解析（业务侧适配器）。

`core/output` 只认识 kind，不认识 Rundown；这里把“这份串联单该用哪个
模板方案”收敛到一个函数，再交给 output 层解析具体文件。

方案 = ``FormType.code``（source=rundown），具体 DOCX/XLSX 仍是
``OutputTpl``。解析顺序：

    显式 tpl_id → 本单 template_code → 栏目字典 template_code
    → 其它启用的 rundown 方案 → 系统内置版式

``Rundown.template_code`` 为空表示“跟随栏目/全局”，非空表示本单显式绑定。
"""

from __future__ import annotations

from core.formtypes import (
    source_kinds,
    text_patterns_for,
    title_prefix_for,
    type_by_code,
)
from core.models import FormType, Rundown, RundownCol
from core.output.templates import resolve_template_info_for
from core import output_bindings


def valid_profile_code(code: str | None) -> str:
    """只接受启用的 source=rundown 方案；未知/停用一律视为未指定。"""
    text = (code or "").strip()
    if not text:
        return ""
    row = type_by_code(text)
    if row is None or row.source != "rundown" or not row.enabled:
        return ""
    return text


def column_profile_code(colname: str | None) -> str:
    name = (colname or "").strip()
    if not name:
        return ""
    row = RundownCol.objects.filter(name=name).only("id", "template_code").first()
    if row is None:
        return ""
    binding = output_bindings.get_column_binding(row)
    code = binding.profile_code if binding and binding.profile_code else row.template_code
    return valid_profile_code(code)


def profile_code_for(rundown: Rundown) -> str:
    """本单实际使用的方案编码；空串表示只能走全局回退。"""
    for code in output_bindings.raw_profile_codes(rundown):
        valid = valid_profile_code(code)
        if valid:
            return valid
    return ""


def candidate_codes(rundown: Rundown) -> list[str]:
    """按优先级返回候选方案，供 output 层统一解析文件。"""
    codes: list[str] = []
    for raw in output_bindings.raw_profile_codes(rundown):
        code = valid_profile_code(raw)
        if code and code not in codes:
            codes.append(code)
    for code in source_kinds("rundown"):
        if code and code not in codes:
            codes.append(code)
    return codes


def resolve_for(rundown: Rundown, fmt: str, tpl_id: int = 0):
    """返回 (路径, 预留行策略)；由调用方决定是否回退内置版式。"""
    return resolve_template_info_for(candidate_codes(rundown), fmt, tpl_id)


def resolve_for_snapshot(rundown: Rundown, snapshot, fmt: str, tpl_id: int = 0):
    """快照打印优先使用快照记录的模板方案，再回退当前解析链。"""
    codes: list[str] = []
    ref = valid_profile_code(getattr(snapshot, "template_ref", ""))
    if ref:
        codes.append(ref)
    for code in candidate_codes(rundown):
        if code not in codes:
            codes.append(code)
    return resolve_template_info_for(codes, fmt, tpl_id)


def title_prefix_for_rundown(rundown: Rundown) -> str:
    code = profile_code_for(rundown)
    return title_prefix_for(code or "rundown")


def text_patterns_for_rundown(rundown: Rundown) -> tuple[str, str]:
    code = profile_code_for(rundown)
    return text_patterns_for(code or "rundown")


def profile_options() -> list[FormType]:
    """新建/编辑页可选的模板方案。"""
    return list(
        FormType.objects.filter(source="rundown", enabled=True)
        .order_by("sortno", "id")
    )
