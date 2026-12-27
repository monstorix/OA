"""串联单快照：冻结投影后的头部、条目与输出绑定，供定稿后历史打印/导出复用。"""

from __future__ import annotations

import json
from datetime import datetime

from core.models import Rundown, RundownCol, RundownSnapshot
from core.output.sources import Source
from core import rd_templates
from core.rd_projection import build_source

KIND_LABELS = {
    RundownSnapshot.KIND_FINAL: "定稿",
    RundownSnapshot.KIND_PRINT: "打印",
    RundownSnapshot.KIND_ARCHIVE: "归档",
    RundownSnapshot.KIND_MANUAL: "手动",
}


def build_payload(rundown: Rundown) -> dict:
    source = build_source(rundown)
    profile_code = rd_templates.profile_code_for(rundown)
    # 栏目元数据（id/name）随快照冻结，供历史版本展示/审计；旧快照无此键
    from core import columns as column_service

    col_name = column_service.rundown_column_name(rundown)
    col_id = 0
    if col_name:
        if getattr(rundown, "column_id", None):
            col_id = int(rundown.column_id)
        else:
            col_id = int(
                RundownCol.objects.filter(name=col_name)
                .values_list("id", flat=True).first() or 0
            )
    return {
        "columns": [{"id": col_id, "name": col_name}] if col_name else [],
        "rundown": {
            "id": rundown.id,
            "rdate": rundown.rdate.isoformat() if rundown.rdate else "",
            "title": rundown.title or "",
            "colname": rundown.colname or "",
            "status": int(rundown.status or 0),
            "owner_name": rundown.owner_name or "",
            "version": int(rundown.version or 0),
        },
        "profile_code": profile_code,
        "header": dict(source.header),
        "items": [dict(item) for item in source.items],
    }


def create_snapshot(rundown: Rundown, *, kind: str = RundownSnapshot.KIND_MANUAL,
                    actor_name: str = "", note: str = "") -> RundownSnapshot:
    payload = build_payload(rundown)
    return RundownSnapshot.objects.create(
        rundown_id=rundown.id,
        version=int(rundown.version or 0),
        kind=kind or RundownSnapshot.KIND_MANUAL,
        payload_json=json.dumps(payload, ensure_ascii=False),
        template_ref=(payload.get("profile_code") or "")[:255],
        created_by_name=(actor_name or "")[:20],
        created_at=datetime.now(),
        note=(note or "")[:255],
    )


def load_payload(snapshot: RundownSnapshot) -> dict:
    try:
        data = json.loads(snapshot.payload_json or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def snapshot_source(snapshot: RundownSnapshot) -> Source:
    data = load_payload(snapshot)
    header = data.get("header") or {}
    items = data.get("items") or []
    return Source(
        "rundown",
        dict(header) if isinstance(header, dict) else {},
        [dict(item) for item in items if isinstance(item, dict)],
    )


def latest_snapshot(rundown: Rundown) -> RundownSnapshot | None:
    return (
        RundownSnapshot.objects.filter(rundown_id=rundown.id)
        .order_by("-id")
        .first()
    )


def resolve_snapshot(rundown: Rundown, raw) -> RundownSnapshot | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text == "latest":
        return latest_snapshot(rundown)
    try:
        snap_id = int(text)
    except (TypeError, ValueError):
        return None
    return RundownSnapshot.objects.filter(pk=snap_id, rundown_id=rundown.id).first()
