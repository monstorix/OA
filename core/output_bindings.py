"""输出绑定服务：OutputBinding 独立配置 + 旧 template_code 字段兼容。

解析顺序（高→低）：
1. 单份串联单绑定
2. 栏目绑定
3. 旧 `Rundown.template_code`
4. 旧 `RundownCol.template_code`
5. 全局绑定
6. 其它启用的串联单方案 / 系统内置版式（由 `core.rd_templates` 兜底）

写入时同时维护旧字段，保证旧脚本、API 与测试读取不失效；删除/清空绑定
时旧字段同步清空。
"""

from __future__ import annotations

from datetime import datetime

from django.db import transaction

from core.models import OutputBinding, Rundown, RundownCol


def _now() -> datetime:
    return datetime.now()


def _targets(scope: int, rundown=None, column=None):
    if scope == OutputBinding.SCOPE_RUNDOWN:
        rid = getattr(rundown, "id", rundown)
        return {"scope": scope, "rundown_id": rid, "column_id": None}
    if scope == OutputBinding.SCOPE_COLUMN:
        cid = getattr(column, "id", column)
        return {"scope": scope, "rundown_id": None, "column_id": cid}
    return {"scope": OutputBinding.SCOPE_GLOBAL, "rundown_id": None, "column_id": None}


def get_binding(scope: int, *, rundown=None, column=None) -> OutputBinding | None:
    return (
        OutputBinding.objects.filter(**_targets(scope, rundown=rundown, column=column))
        .order_by("-id")
        .first()
    )


def get_rundown_binding(rundown) -> OutputBinding | None:
    return get_binding(OutputBinding.SCOPE_RUNDOWN, rundown=rundown)


def get_column_binding(column) -> OutputBinding | None:
    return get_binding(OutputBinding.SCOPE_COLUMN, column=column)


def get_global_binding() -> OutputBinding | None:
    return get_binding(OutputBinding.SCOPE_GLOBAL)


@transaction.atomic
def set_binding(scope: int, *, rundown=None, column=None, profile_code: str = "",
                reserve_policy: str = "", note: str = "",
                actor_name: str = "") -> OutputBinding | None:
    """写入/更新绑定；profile_code 与 reserve_policy 都为空时删除绑定。"""
    targets = _targets(scope, rundown=rundown, column=column)
    code = (profile_code or "").strip()[:20]
    policy = (reserve_policy or "").strip()[:10]
    existing = OutputBinding.objects.filter(**targets).order_by("-id").first()
    if not code and not policy:
        if existing is not None:
            existing.delete()
        binding = None
    elif existing is None:
        binding = OutputBinding.objects.create(
            **targets,
            profile_code=code,
            reserve_policy=policy,
            note=(note or "").strip()[:255],
            updated_at=_now(),
            updated_by_name=(actor_name or "")[:20],
        )
    else:
        existing.profile_code = code
        existing.reserve_policy = policy
        existing.note = (note or "").strip()[:255]
        existing.updated_at = _now()
        existing.updated_by_name = (actor_name or "")[:20]
        existing.save(
            update_fields=[
                "profile_code", "reserve_policy", "note",
                "updated_at", "updated_by_name",
            ]
        )
        binding = existing
    # 镜像旧字段，兼容既有读取路径与 API/测试
    if scope == OutputBinding.SCOPE_RUNDOWN and rundown is not None:
        rid = getattr(rundown, "id", rundown)
        Rundown.objects.filter(pk=rid).update(template_code=code)
        if hasattr(rundown, "template_code"):
            rundown.template_code = code
    elif scope == OutputBinding.SCOPE_COLUMN and column is not None:
        cid = getattr(column, "id", column)
        RundownCol.objects.filter(pk=cid).update(template_code=code)
        if hasattr(column, "template_code"):
            column.template_code = code
    return binding


def set_rundown_binding(rundown, profile_code: str, *, reserve_policy: str = "",
                        note: str = "", actor_name: str = "") -> OutputBinding | None:
    return set_binding(
        OutputBinding.SCOPE_RUNDOWN, rundown=rundown,
        profile_code=profile_code, reserve_policy=reserve_policy,
        note=note, actor_name=actor_name,
    )


def set_column_binding(column, profile_code: str, *, reserve_policy: str = "",
                       note: str = "", actor_name: str = "") -> OutputBinding | None:
    return set_binding(
        OutputBinding.SCOPE_COLUMN, column=column,
        profile_code=profile_code, reserve_policy=reserve_policy,
        note=note, actor_name=actor_name,
    )


def set_global_binding(profile_code: str, *, reserve_policy: str = "",
                       note: str = "", actor_name: str = "") -> OutputBinding | None:
    return set_binding(
        OutputBinding.SCOPE_GLOBAL,
        profile_code=profile_code, reserve_policy=reserve_policy,
        note=note, actor_name=actor_name,
    )


def raw_profile_codes(rundown: Rundown) -> list[str]:
    """按解析顺序返回未校验的方案编码候选（去重，保持优先级）。"""
    codes: list[str] = []
    binding = get_rundown_binding(rundown)
    if binding and binding.profile_code:
        codes.append(binding.profile_code.strip())
    col_name = (getattr(rundown, "colname", "") or "").strip()
    col = None
    default_col_id = getattr(rundown, "default_column_id", None)
    if default_col_id:
        col = (
            RundownCol.objects.filter(pk=default_col_id)
            .only("id", "template_code").first()
        )
    if col is None and col_name:
        col = RundownCol.objects.filter(name=col_name).only("id", "template_code").first()
    if col is not None:
        col_binding = get_column_binding(col)
        if col_binding and col_binding.profile_code:
            codes.append(col_binding.profile_code.strip())
    legacy_rd = (getattr(rundown, "template_code", "") or "").strip()
    if legacy_rd:
        codes.append(legacy_rd)
    if col is not None:
        legacy_col = (col.template_code or "").strip()
        if legacy_col:
            codes.append(legacy_col)
    global_binding = get_global_binding()
    if global_binding and global_binding.profile_code:
        codes.append(global_binding.profile_code.strip())
    seen: set[str] = set()
    result: list[str] = []
    for code in codes:
        if code and code not in seen:
            seen.add(code)
            result.append(code)
    return result
