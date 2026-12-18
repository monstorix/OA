"""稿件归类引擎：按可维护规则给出平台、类型与专栏标签建议。

匹配只用确定性信号：
- 标题/正文关键词（复用 DocTitlePlain / DocPlain 的原生去空白纯文本口径）；
- 排除词（标题或正文出现即否决）；
- 语义段落信号（复用 core.api.text.paragraphs / semantic_rules 的
  同期声、现场声、导语识别结果）。

规则由 TagRule 维护，不依赖外部 AI 服务，结果可解释、可预览、可批量应用。
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from core.tagconfig import DEFAULT_PLATFORM

_WS_RE = re.compile(r"[\s\u3000]+")
_TAG_RE = re.compile(r"<[^>]+>")
_SPLIT_RE = re.compile(r"[\r\n,，;；]+")


def compact(text) -> str:
    """去空白并小写，对齐 DocTitlePlain / DocPlain 的匹配口径。"""
    return _WS_RE.sub("", str(text or "")).lower()


def compact_html(content) -> str:
    """HTML 正文的紧凑纯文本，口径与 DocPlain 生成列保持一致。"""
    return compact(_TAG_RE.sub(" ", str(content or "")))


def split_keywords(raw) -> list[str]:
    """按换行、逗号、分号拆分关键词并去重，保留录入时的显示形式。"""
    out: list[str] = []
    seen: set[str] = set()
    for chunk in _SPLIT_RE.split(str(raw or "")):
        item = chunk.strip()
        if not item:
            continue
        key = compact(item)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _platform_label_map(platform_names=None) -> dict[int, str]:
    raw = platform_names if platform_names is not None else DEFAULT_PLATFORM
    result: dict[int, str] = {}
    for key, value in raw.items():
        if isinstance(value, (tuple, list)):
            label = str(value[0]) if value else ""
        else:
            label = str(value or "")
        try:
            result[int(key)] = label or str(key)
        except (TypeError, ValueError):
            continue
    return result


def _signals_from_content(title: str, content: str | None) -> dict[str, int]:
    """统计正文里的采访性语义段落数量。"""
    counts = {"sync": 0, "scene": 0, "lead": 0}
    if not (content or "").strip():
        return counts
    try:
        from core.api.text import paragraphs

        rows = paragraphs(content, title=title)
    except Exception:  # noqa: BLE001 —— 归类不应因单篇正文解析失败而中断
        rows = []
    for row in rows:
        role = row.get("role")
        if role in counts:
            counts[role] += 1
    return counts


def rule_needs_signals(rule) -> bool:
    return any(
        int(getattr(rule, "min_" + key, 0) or 0) > 0
        for key in ("sync", "scene", "lead")
    )


def rules_need_signals(rules) -> bool:
    return any(rule_needs_signals(rule) for rule in rules)


def build_facts(
    title: str,
    content: str | None = None,
    *,
    title_plain: str | None = None,
    body_plain: str | None = None,
    signals: dict | None = None,
) -> dict:
    """构造一篇稿件的匹配事实；信号按需惰性计算。"""
    facts = {
        "title": title or "",
        "content": content,
        "title_plain": compact(title_plain) if title_plain is not None else compact(title),
        "body_plain": compact(body_plain) if body_plain is not None else compact_html(content),
        "signals": signals,
    }
    return facts


def _ensure_signals(facts: dict) -> dict[str, int]:
    signals = facts.get("signals")
    if signals is None:
        signals = _signals_from_content(facts.get("title") or "", facts.get("content"))
        facts["signals"] = signals
    return signals


def facts_from_row(row: dict, *, need_signals: bool = False) -> dict:
    """把数据库行（含生成列）转换为匹配事实。"""
    title = row.get("DocTitle") or ""
    signals = None
    if need_signals:
        signals = _signals_from_content(title, row.get("DocContent"))
    return build_facts(
        title,
        row.get("DocContent"),
        title_plain=row.get("DocTitlePlain"),
        body_plain=row.get("DocPlain"),
        signals=signals,
    )


@dataclass
class RuleHit:
    rule: object
    title_hit: bool
    keyword_hits: int
    matched_keywords: list[str]
    signals: dict[str, int]
    signal_total: int
    reason: str


def _scope_texts(facts: dict, scope: str) -> list[str]:
    title = facts.get("title_plain") or ""
    body = facts.get("body_plain") or ""
    if scope == "title":
        return [title]
    if scope == "content":
        return [body]
    return [title, body]


def rule_hit(rule, facts: dict) -> RuleHit | None:
    """规则命中返回依据，未命中返回 None。"""
    if not getattr(rule, "enabled", True):
        return None

    keywords = split_keywords(getattr(rule, "keywords", "") or "")
    excludes = split_keywords(getattr(rule, "exclude_keywords", "") or "")
    title_text = facts.get("title_plain") or ""
    body_text = facts.get("body_plain") or ""

    if excludes:
        both = [title_text, body_text]
        if any(compact(word) in both[0] or compact(word) in both[1] for word in excludes):
            return None

    scope = getattr(rule, "keyword_scope", "both") or "both"
    if scope not in ("both", "title", "content"):
        scope = "both"
    scope_texts = _scope_texts(facts, scope)

    matched: list[str] = []
    keyword_ok = True
    keyword_configured = bool(keywords)
    if keyword_configured:
        for word in keywords:
            key = compact(word)
            if key and any(key in text for text in scope_texts):
                matched.append(word)
        mode = getattr(rule, "keyword_mode", "any") or "any"
        if mode == "all":
            keyword_ok = len(matched) >= len(keywords)
        else:
            need = max(1, int(getattr(rule, "min_keyword_hits", 1) or 1))
            keyword_ok = len(matched) >= need

    thresholds = []
    for name in ("sync", "scene", "lead"):
        need = int(getattr(rule, "min_" + name, 0) or 0)
        if need > 0:
            thresholds.append((name, need))

    signals = _ensure_signals(facts) if thresholds else {}
    signal_ok = True
    if thresholds:
        mode = getattr(rule, "signal_mode", "all") or "all"
        if mode == "any":
            signal_ok = any(signals.get(name, 0) >= need for name, need in thresholds)
        else:
            signal_ok = all(signals.get(name, 0) >= need for name, need in thresholds)

    if not keyword_configured and not thresholds:
        return None

    if keyword_configured and thresholds:
        combine = getattr(rule, "condition_mode", "all") or "all"
        if combine == "any":
            if not (keyword_ok or signal_ok):
                return None
        elif not (keyword_ok and signal_ok):
            return None
    elif keyword_configured and not keyword_ok:
        return None
    elif thresholds and not signal_ok:
        return None

    shown_matched = matched if keyword_ok else []
    title_hit = bool(
        shown_matched and any(compact(word) in title_text for word in shown_matched)
    )
    reason_parts: list[str] = []
    if shown_matched:
        shown = "、".join(shown_matched[:3])
        if len(shown_matched) > 3:
            shown += " 等"
        where = "标题命中" if title_hit else "正文命中"
        reason_parts.append("%s「%s」" % (where, shown))
    if thresholds:
        signal_names = {"sync": "同期声", "scene": "现场声", "lead": "导语"}
        for name, need in thresholds:
            actual = signals.get(name, 0)
            if actual >= need:
                reason_parts.append("%s %d 段" % (signal_names[name], actual))
    signal_total = sum(
        int(signals.get(name, 0) or 0)
        for name, need in thresholds
        if int(signals.get(name, 0) or 0) >= need
    ) if thresholds else 0
    return RuleHit(
        rule=rule,
        title_hit=title_hit,
        keyword_hits=len(shown_matched),
        matched_keywords=matched,
        signals=signals if thresholds else {},
        signal_total=signal_total,
        reason="；".join(reason_parts),
    )


def _hit_order(hit: RuleHit):
    rule = hit.rule
    return (
        -int(getattr(rule, "priority", 0) or 0),
        0 if hit.title_hit else 1,
        -hit.keyword_hits,
        -hit.signal_total,
        int(getattr(rule, "id", 0) or 0),
    )


def _base_suggestion(hit: RuleHit) -> dict:
    rule = hit.rule
    return {
        "rule_id": int(getattr(rule, "id", 0) or 0),
        "reason": hit.reason,
        "priority": int(getattr(rule, "priority", 0) or 0),
        "title_hit": hit.title_hit,
        "keyword_hits": hit.keyword_hits,
        "signal_total": hit.signal_total,
        "auto": bool(getattr(rule, "auto_fill", True)),
    }


def suggest_from_facts(facts: dict, rules, *, platform_names=None) -> dict:
    """根据事实与规则返回平台/类型/专栏建议。"""
    rules = [rule for rule in rules if getattr(rule, "enabled", True)]
    names = _platform_label_map(platform_names)
    platform_hits: list[RuleHit] = []
    type_hits: list[RuleHit] = []
    column_hits: list[RuleHit] = []
    for rule in rules:
        hit = rule_hit(rule, facts)
        if hit is None:
            continue
        target = getattr(rule, "target_kind", "tag")
        if target == "platform":
            if getattr(rule, "platform_value", None) is None:
                continue
            platform_hits.append(hit)
            continue
        tag = getattr(rule, "tag", None)
        if tag is None:
            continue
        kind = int(getattr(tag, "kind", 0) or 0)
        if kind == 2:
            type_hits.append(hit)
        elif kind == 3:
            column_hits.append(hit)

    platform = None
    if platform_hits:
        best = min(platform_hits, key=_hit_order)
        value = int(best.rule.platform_value)
        platform = dict(_base_suggestion(best))
        platform.update({
            "value": value,
            "key": str(value),
            "label": names.get(value, "平台 %d" % value),
        })

    type_sug = None
    if type_hits:
        best = min(type_hits, key=_hit_order)
        tag = best.rule.tag
        type_sug = dict(_base_suggestion(best))
        type_sug.update({
            "tag_id": int(tag.id),
            "name": tag.name or "",
            "kind": 2,
        })

    # 同一专栏被多条规则命中时只保留最优的一条
    best_columns: dict[int, RuleHit] = {}
    for hit in column_hits:
        tag = hit.rule.tag
        tag_id = int(tag.id)
        current = best_columns.get(tag_id)
        if current is None or _hit_order(hit) < _hit_order(current):
            best_columns[tag_id] = hit
    columns = []
    for tag_id, hit in sorted(best_columns.items(), key=lambda item: _hit_order(item[1])):
        tag = hit.rule.tag
        item = dict(_base_suggestion(hit))
        item.update({
            "tag_id": int(tag.id),
            "name": tag.name or "",
            "kind": 3,
        })
        columns.append(item)

    return {"platform": platform, "type": type_sug, "columns": columns}


def suggest_document(
    title: str,
    content: str | None,
    rules,
    *,
    platform_names=None,
) -> dict:
    rules = list(rules)
    signals = None
    if rules_need_signals(rules):
        signals = _signals_from_content(title or "", content)
    facts = build_facts(title, content, signals=signals)
    return suggest_from_facts(facts, rules, platform_names=platform_names)


def suggest_doc_row(row: dict, rules, *, platform_names=None, need_signals=None) -> dict:
    rules = list(rules)
    if need_signals is None:
        need_signals = rules_need_signals(rules)
    facts = facts_from_row(row, need_signals=need_signals)
    return suggest_from_facts(facts, rules, platform_names=platform_names)


def load_rules(*, auto_only: bool = False):
    """读取启用规则；调用方应按请求复用返回列表。"""
    from core.models import TagRule

    qs = TagRule.objects.filter(enabled=True).select_related("tag").order_by("-priority", "id")
    if auto_only:
        qs = qs.filter(auto_fill=True)
    return list(qs)


def tag_map_for_docs(doc_ids) -> dict[int, list[dict]]:
    """返回稿件当前标签列表（只含类型/专栏）。"""
    doc_ids = list(doc_ids)
    if not doc_ids:
        return {}
    from core.models import DocTag, Tag

    links = list(
        DocTag.objects.filter(doc_id__in=doc_ids).values_list("doc_id", "tag_id")
    )
    tags = Tag.objects.in_bulk({int(tag_id) for _, tag_id in links}) if links else {}
    result: dict[int, list[dict]] = {}
    for doc_id, tag_id in links:
        tag = tags.get(int(tag_id))
        if tag is None:
            continue
        kind = int(tag.kind or 3)
        if kind not in (2, 3):
            continue
        result.setdefault(int(doc_id), []).append({
            "id": int(tag.id),
            "name": tag.name or "",
            "kind": kind,
        })
    for items in result.values():
        items.sort(key=lambda item: (item["kind"], item["id"]))
    return result


def preview_docs(docs, rules, *, platform_names=None, existing_tags=None) -> list[dict]:
    """对一组稿件行给出归类预览（不写库）。

    ``docs`` 为含 id/DocTitle/DocTitlePlain/DocPlain/type 的字典列表；
    需要语义信号时调用方应同时带上 DocContent。
    """
    rules = list(rules)
    need_signals = rules_need_signals(rules)
    doc_ids = [int(doc["id"]) for doc in docs]
    if existing_tags is None:
        existing_tags = tag_map_for_docs(doc_ids)
    names = _platform_label_map(platform_names)
    rows = []
    for doc in docs:
        doc_id = int(doc["id"])
        suggestion = suggest_doc_row(
            doc, rules, platform_names=platform_names, need_signals=need_signals,
        )
        current_platform = int(doc.get("type") or 0)
        tags = existing_tags.get(doc_id, [])
        current_types = [tag for tag in tags if tag["kind"] == 2]
        current_columns = [tag for tag in tags if tag["kind"] == 3]
        rows.append({
            "id": doc_id,
            "title": doc.get("DocTitle") or "",
            "platform": {
                "current": current_platform,
                "current_label": names.get(current_platform, "平台 %d" % current_platform),
                "suggested": suggestion["platform"],
            },
            "type": {
                "current": current_types,
                "suggested": suggestion["type"],
            },
            "columns": {
                "current": current_columns,
                "suggested": suggestion["columns"],
            },
        })
    return rows


def scan_rule_matches(rule, *, limit: int = 30) -> tuple[int, list[dict]]:
    """统计单条规则在未删除稿件中的命中情况，并返回少量样例。"""
    from core.models import Doc

    need_signals = rule_needs_signals(rule)
    fields = ["id", "DocTitle", "DocTitlePlain", "DocPlain"]
    if need_signals:
        fields.append("DocContent")
    total = 0
    samples: list[dict] = []
    for row in Doc.objects.filter(deleted_at__isnull=True).values(*fields).iterator(chunk_size=500):
        facts = facts_from_row(row, need_signals=need_signals)
        hit = rule_hit(rule, facts)
        if hit is None:
            continue
        total += 1
        if len(samples) < limit:
            samples.append({
                "id": int(row["id"]),
                "title": row.get("DocTitle") or "",
                "reason": hit.reason,
            })
    return total, samples


def scan_docs_for_rules(
    queryset,
    rules,
    *,
    platform_names=None,
    limit: int = 30,
    apply_platform: bool = True,
    apply_type: bool = True,
    apply_columns: bool = True,
    fill_type_only: bool = True,
):
    """扫描查询集，返回预览行与总命中/变更统计（不写库）。"""
    from core.models import Doc

    rules = list(rules)
    need_signals = rules_need_signals(rules)
    fields = ["id", "DocTitle", "DocTitlePlain", "DocPlain", "type"]
    if need_signals:
        fields.append("DocContent")
    docs = list(queryset.values(*fields))
    rows = preview_docs(docs, rules, platform_names=platform_names)
    changed = []
    for row in rows:
        platform_changed = bool(
            apply_platform
            and row["platform"]["suggested"]
            and int(row["platform"]["suggested"]["value"]) != int(row["platform"]["current"])
        )
        type_diff = bool(
            row["type"]["suggested"]
            and (
                not row["type"]["current"]
                or row["type"]["current"][0]["id"] != row["type"]["suggested"]["tag_id"]
            )
        )
        type_changed = bool(
            apply_type and type_diff
            and (not fill_type_only or not row["type"]["current"])
        )
        column_new = (
            [
                item for item in row["columns"]["suggested"]
                if item["tag_id"] not in {tag["id"] for tag in row["columns"]["current"]}
            ]
            if apply_columns else []
        )
        if platform_changed or type_changed or column_new:
            changed.append((row, platform_changed, type_changed, column_new))
    return {
        "rows": rows,
        "changed_count": len(changed),
        "sample": [
            {"id": row["id"], "title": row["title"],
             "platform": platform_changed, "type": type_changed,
             "columns": [item["name"] for item in column_new]}
            for row, platform_changed, type_changed, column_new in changed[:limit]
        ],
    }


def apply_classification(
    doc_ids,
    rules,
    *,
    apply_platform: bool = True,
    apply_type: bool = True,
    apply_columns: bool = True,
    fill_type_only: bool = True,
    platform_names=None,
) -> dict:
    """按规则批量归类并写库，返回变更统计。

    只补齐/追加，不删除已有专栏；类型标签在非仅补齐模式下替换旧类型；
    平台仅在有规则建议且与当前不同时才更新。
    """
    from django.db import transaction
    from core.models import Doc, DocTag, Tag

    doc_ids = [int(doc_id) for doc_id in doc_ids if int(doc_id or 0) > 0]
    rules = list(rules)
    summary = {
        "scanned": 0,
        "platform_changed": 0,
        "type_changed": 0,
        "columns_added": 0,
    }
    if not doc_ids or not rules:
        return summary

    need_signals = rules_need_signals(rules)
    fields = ["id", "DocTitle", "DocTitlePlain", "DocPlain", "type"]
    if need_signals:
        fields.append("DocContent")
    existing_tags = tag_map_for_docs(doc_ids)
    platform_updates: dict[int, list[int]] = {}
    type_replacements: list[int] = []
    type_links: list[tuple[int, int]] = []
    column_links: list[tuple[int, int]] = []

    for chunk_start in range(0, len(doc_ids), 200):
        chunk = doc_ids[chunk_start:chunk_start + 200]
        rows = list(Doc.objects.filter(id__in=chunk).values(*fields))
        rows_by_id = {int(row["id"]): row for row in rows}
        for doc_id in chunk:
            row = rows_by_id.get(doc_id)
            if row is None:
                continue
            summary["scanned"] += 1
            suggestion = suggest_doc_row(
                row, rules, platform_names=platform_names, need_signals=need_signals,
            )
            tags = existing_tags.get(doc_id, [])
            current_types = [tag for tag in tags if tag["kind"] == 2]
            current_columns = {tag["id"] for tag in tags if tag["kind"] == 3}

            if apply_platform and suggestion["platform"]:
                new_value = int(suggestion["platform"]["value"])
                if new_value != int(row.get("type") or 0):
                    platform_updates.setdefault(new_value, []).append(doc_id)

            if apply_type and suggestion["type"]:
                new_type_id = int(suggestion["type"]["tag_id"])
                current_type_ids = {tag["id"] for tag in current_types}
                if current_type_ids != {new_type_id}:
                    if not fill_type_only or not current_types:
                        if current_types:
                            type_replacements.append(doc_id)
                        type_links.append((doc_id, new_type_id))

            if apply_columns and suggestion["columns"]:
                for item in suggestion["columns"]:
                    tag_id = int(item["tag_id"])
                    if tag_id not in current_columns:
                        column_links.append((doc_id, tag_id))
                        current_columns.add(tag_id)

    with transaction.atomic():
        for value, ids in platform_updates.items():
            count = Doc.objects.filter(id__in=ids).update(type=value)
            summary["platform_changed"] += int(count or 0)
        if type_replacements:
            type_tag_ids = list(Tag.objects.filter(kind=2).values_list("id", flat=True))
            if type_tag_ids:
                DocTag.objects.filter(
                    doc_id__in=type_replacements, tag_id__in=type_tag_ids,
                ).delete()
        if type_links:
            DocTag.objects.bulk_create(
                [DocTag(doc_id=doc_id, tag_id=tag_id) for doc_id, tag_id in type_links],
                ignore_conflicts=True,
            )
            summary["type_changed"] += len(type_links)
        if column_links:
            DocTag.objects.bulk_create(
                [DocTag(doc_id=doc_id, tag_id=tag_id) for doc_id, tag_id in column_links],
                ignore_conflicts=True,
            )
            summary["columns_added"] += len(column_links)
    return summary
