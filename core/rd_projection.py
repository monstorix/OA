"""串联单输出投影：把节目编排数据投影成打印/导出所需的 Source。

领域模型保存节目语义（真实展示标题、计划时长秒数、可选来源/署名）；
打印标题前缀、序号、时长格式与来源兜底在这里统一计算，不写回业务字段。
"""

from __future__ import annotations

from datetime import datetime

from core import rd_templates
from core.common import to_int
from core.output import assemble
from core.output.sources import Source
from core.rd_common import (
    _doc_snapshots,
    _duration_human,
    _duration_sum,
    _item_rows,
    item_title_prefix,
)
from core.siteconfig import site_name

WEEKDAY_NAMES = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def format_duration_seconds(seconds) -> str:
    value = max(0, int(seconds or 0))
    return f"{value // 60}:{value % 60:02d}"


def _normalize_rows(rd, rows: list[dict] | None) -> list[dict]:
    return [dict(row) for row in (_item_rows(rd) if rows is None else rows)]


def build_header(rd, rows: list[dict], *, head_overrides: dict | None = None) -> dict[str, str]:
    head = head_overrides or {}
    title_text = head.get("title", rd.title or "")
    full_col = head.get("colname", rd.colname or "")
    total_seconds, bad = _duration_sum(rows)
    duration = _duration_human(total_seconds)
    if bad:
        duration += "（另有 %d 条待核）" % bad
    date_text = rd.rdate.strftime("%Y-%m-%d") if rd.rdate else ""
    weekday = WEEKDAY_NAMES[rd.rdate.weekday()] if rd.rdate else ""
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    header = {
        "{sitename}": site_name(),
        "{date}": date_text,
        "{weekday}": weekday,
        "{title}": title_text,
        "{col}": full_col,
        "{colname}": full_col,
        "{totdur}": duration,
        "{count}": str(len(rows)),
        "{creator}": rd.creator_name or "",
        "{owner}": getattr(rd, "owner_name", "") or rd.creator_name or "",
        "{generated_at}": generated,
    }
    header.update({
        "{rd_sitename}": header["{sitename}"],
        "{rd_date}": date_text,
        "{rd_weekday}": weekday,
        "{rd_title}": header["{title}"],
        "{rd_col}": header["{col}"],
        "{rd_colname}": header["{colname}"],
        "{rd_totdur}": duration,
        "{rd_count}": header["{count}"],
        "{rd_creator}": header["{creator}"],
        "{rd_owner}": header["{owner}"],
        "{rd_generated_at}": generated,
    })
    return header


def _display_title(rd, row: dict, snapshots: dict[int, dict],
                   prefix: str = "") -> tuple[str, str]:
    """返回 (展示标题, 打印标题)。

    ``prefix`` 由条目主栏目生成（不再取稿件分类标签）；旧数据若标题里仍带
    打印前缀（等于 prefix+原题），做一次安全剥离，避免迁移遗漏时打印双前缀。
    """
    doc_id = to_int(row.get("doc_id"), 0)
    item_type = to_int(row.get("item_type"), 1)
    snapshot = snapshots.get(doc_id) if doc_id else None
    title = (row.get("title") or "").strip()
    effective_prefix = prefix or (snapshot or {}).get("prefix") or ""
    raw_title = (snapshot or {}).get("raw_title") or ""
    if item_type == 0 and snapshot:
        if not title:
            title = raw_title
        elif effective_prefix and title == effective_prefix + raw_title:
            title = raw_title
    if item_type == 0 and doc_id and effective_prefix:
        print_title = title if title.startswith(effective_prefix) else effective_prefix + title
    else:
        print_title = title
    return title, print_title


def build_items(
    rd,
    rows: list[dict],
    *,
    item_overrides: dict | None = None,
    full_col: str | None = None,
) -> list[dict[str, str]]:
    overrides = item_overrides or {}
    if full_col is None:
        full_col = rd.colname or ""
    doc_ids = [row["doc_id"] for row in rows if to_int(row.get("doc_id"), 0)]
    prefix_pattern = rd_templates.title_prefix_for_rundown(rd)
    snapshots = _doc_snapshots(doc_ids, prefix_pattern) if doc_ids else {}
    doc_metas = assemble.doc_meta_map(doc_ids) if doc_ids else {}
    empty_doc_item = assemble.doc_item_tokens({})
    items: list[dict[str, str]] = []
    for seq, row in enumerate(rows, start=1):
        doc_id = to_int(row.get("doc_id"), 0)
        snapshot = snapshots.get(doc_id) if doc_id else None
        colname = (row.get("colname") or full_col or "").strip()
        colnames = list(row.get("colnames") or [])
        if not colnames and colname:
            colnames = [colname]
        prefix = item_title_prefix(prefix_pattern, snapshot, colname) if doc_id else ""
        display_title, print_title = _display_title(rd, row, snapshots, prefix)
        duration = row.get("duration") or ""
        planned = row.get("planned_duration_seconds")
        if planned is not None:
            duration = format_duration_seconds(planned)
        colname = colname or full_col
        reporter = row.get("reporter") or ""
        if not reporter and snapshot:
            reporter = snapshot.get("reporter") or ""
        source = row.get("source") or ""
        if not source and snapshot:
            source = snapshot.get("source") or ""
        remark = row.get("remark") or ""
        override = overrides.get(str(row.get("id"))) or {}
        if "title" in override:
            print_title = override["title"]
        if "colname" in override:
            colname = override["colname"]
        if "reporter" in override:
            reporter = override["reporter"]
        if "duration" in override:
            duration = override["duration"]
        if "source" in override:
            source = override["source"]
        if "remark" in override:
            remark = override["remark"]
        item = {
            "{i_seq}": str(seq),
            "{i_colname}": colname or "",
            "{i_columns}": "、".join(colnames) if colnames else (colname or ""),
            "{i_title}": print_title or "",
            "{i_display_title}": display_title or "",
            "{i_reporter}": reporter or "",
            "{i_duration}": duration or "",
            "{i_source}": source or "",
            "{i_remark}": remark or "",
            "{i_docid}": ("#%d" % doc_id) if doc_id else "",
            "{i_type}": "系统稿件" if doc_id else "自拟",
        }
        item.update(empty_doc_item)
        meta = doc_metas.get(doc_id)
        if meta:
            item.update(assemble.doc_item_tokens(meta))
        items.append(item)
    return items


def build_source(
    rd,
    rows: list[dict] | None = None,
    *,
    overrides: dict | None = None,
) -> Source:
    """把串联单投影为输出域 Source；``overrides`` 为打印校订层。"""
    normalized = _normalize_rows(rd, rows)
    corrections = overrides or {}
    head_overrides = corrections.get("h") or {}
    item_overrides = corrections.get("i") or {}
    if item_overrides:
        # 打印校订改了时长时，合计需按校订值重算（与旧输出行为一致）
        for row in normalized:
            override = item_overrides.get(str(row.get("id"))) or {}
            if "duration" in override:
                row["duration"] = override["duration"]
                row["planned_duration_seconds"] = None
    header = build_header(rd, normalized, head_overrides=head_overrides)
    doc_ids = [row["doc_id"] for row in normalized if to_int(row.get("doc_id"), 0)]
    if doc_ids:
        header.update(assemble.linked_doc_summary(doc_ids))
    items = build_items(
        rd, normalized, item_overrides=item_overrides,
        full_col=head_overrides.get("colname", rd.colname or ""),
    )
    return Source("rundown", header, items)
