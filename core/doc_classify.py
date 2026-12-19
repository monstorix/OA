"""稿件归类引擎：按可维护规则给出平台、类型与专栏标签建议。

匹配只用确定性信号：
- 标题/正文关键词（复用 DocTitlePlain / DocPlain 的原生去空白纯文本口径）；
- 排除词（标题或正文出现即否决）；
- 语义段落信号（复用 core.semantic_rules 的同期声、现场声、导语识别口径）。

规则由 TagRule 维护，一条规则可以并行指定平台、类型与若干专栏标签；
同一非空互斥分组内只有命中效果最优的一条规则生效。支持数据库预筛、
流式扫描与分块写入，避免大库全量操作时一次性把全部稿件读入内存。
"""

from __future__ import annotations

from dataclasses import dataclass
import re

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


def _platform_doctype(platform) -> str:
    text = (getattr(platform, "doctype_label", "") or "").strip()
    if text:
        return text
    return "%s稿件" % (getattr(platform, "name", "") or "")


def _signals_from_content(title: str, content: str | None) -> dict[str, int]:
    """统计正文里的采访性语义段落数量。

    只做段落切分与段首标签匹配，不构造完整段落对象；比通用段落接口更轻，
    适合旧稿批量扫描时逐篇调用。
    """
    counts = {"sync": 0, "scene": 0, "lead": 0}
    if not (content or "").strip():
        return counts
    try:
        from core.api.text import html_to_plain
        from core.semantic_rules import load_rules, strip_leading_title_lines

        lines = html_to_plain(content).split("\n")
        lines = strip_leading_title_lines(lines, title)
        labels = load_rules().labels
    except Exception:  # noqa: BLE001 —— 归类不应因规则/正文异常而中断
        return counts
    for line in lines:
        text = (line or "").lstrip()
        if not text:
            continue
        for label in labels:
            matched = False
            for pattern in label.patterns:
                if pattern.match(text):
                    if label.role in counts:
                        counts[label.role] += 1
                    matched = True
                    break
            if matched:
                break
    return counts


@dataclass
class PreparedRule:
    rule: object
    id: int
    priority: int
    auto_fill: bool
    platform: object | None
    tags: list
    exclusive_group: str
    keywords: list[tuple[str, str]]
    excludes: list[str]
    keyword_scope: str
    keyword_mode: str
    min_keyword_hits: int
    thresholds: list[tuple[str, int]]
    signal_mode: str
    condition_mode: str


def rule_needs_signals(rule) -> bool:
    if isinstance(rule, PreparedRule):
        return bool(rule.thresholds)
    return any(
        int(getattr(rule, "min_" + key, 0) or 0) > 0
        for key in ("sync", "scene", "lead")
    )


def rules_need_signals(rules) -> bool:
    return any(rule_needs_signals(rule) for rule in rules)


def rule_tags(rule) -> list:
    """取规则的全部标签目标（兼容旧 ``tag`` 单值与新 ``target_tags``）。"""
    tags = []
    seen = set()

    def add(tag):
        if tag is None:
            return
        key = getattr(tag, "pk", None)
        if key is None:
            key = id(tag)
        if key in seen:
            return
        seen.add(key)
        tags.append(tag)

    add(getattr(rule, "tag", None))
    if getattr(rule, "pk", None):
        try:
            for tag in rule.target_tags.all():
                add(tag)
        except Exception:  # noqa: BLE001 —— 未迁移/无库环境下的单测兼容
            pass
    return tags


def prepare_rule(rule) -> PreparedRule:
    source = getattr(rule, "source", "manual") or "manual"
    keywords = []
    column_tag = None
    if source == "column_name":
        # 专栏名派生规则：关键词由专栏标签名动态生成，标签改名后自动跟随；
        # 不需要管理员手工维护关键词。
        column_tag = next(
            (
                tag for tag in rule_tags(rule)
                if int(getattr(tag, "kind", 3) or 3) == 3
            ),
            None,
        )
        name = (getattr(column_tag, "name", "") or "").strip()
        compact_name = compact(name)
        if compact_name:
            mode = getattr(rule, "column_match_mode", "marker") or "marker"
            if mode == "any":
                keywords.append((name, compact_name))
            else:
                raw = "【%s】" % name
                keywords.append((raw, compact(raw)))
    else:
        for raw in split_keywords(getattr(rule, "keywords", "") or ""):
            key = compact(raw)
            if key:
                keywords.append((raw, key))
    excludes = []
    for raw in split_keywords(getattr(rule, "exclude_keywords", "") or ""):
        key = compact(raw)
        if key:
            excludes.append(key)
    thresholds = []
    if source != "column_name":
        for name in ("sync", "scene", "lead"):
            need = int(getattr(rule, "min_" + name, 0) or 0)
            if need > 0:
                thresholds.append((name, need))
    platform = getattr(rule, "platform", None)
    if platform is not None and not getattr(platform, "enabled", True):
        platform = None
    scope = getattr(rule, "keyword_scope", "both") or "both"
    if scope not in ("both", "title", "content"):
        scope = "both"
    keyword_mode = getattr(rule, "keyword_mode", "any") or "any"
    signal_mode = getattr(rule, "signal_mode", "all") or "all"
    condition_mode = getattr(rule, "condition_mode", "all") or "all"
    return PreparedRule(
        rule=rule,
        id=int(getattr(rule, "id", 0) or 0),
        priority=int(getattr(rule, "priority", 0) or 0),
        auto_fill=bool(getattr(rule, "auto_fill", True)),
        platform=platform,
        tags=rule_tags(rule),
        exclusive_group=str(getattr(rule, "exclusive_group", "") or "").strip()[:40],
        keywords=keywords,
        excludes=excludes,
        keyword_scope=scope,
        keyword_mode=(
            "any" if source == "column_name" else (
                "all" if keyword_mode == "all" else "any"
            )
        ),
        min_keyword_hits=(
            1 if source == "column_name"
            else max(1, int(getattr(rule, "min_keyword_hits", 1) or 1))
        ),
        thresholds=thresholds,
        signal_mode="any" if signal_mode == "any" else "all",
        condition_mode="any" if condition_mode == "any" else "all",
    )


def prepare_rules(rules) -> list[PreparedRule]:
    prepared = []
    for rule in rules:
        if not getattr(rule, "enabled", True):
            continue
        item = prepare_rule(rule)
        if item.platform is None and not item.tags:
            continue
        prepared.append(item)
    return prepared


def _as_prepared(rules) -> list[PreparedRule]:
    rules = list(rules)
    if not rules:
        return []
    if isinstance(rules[0], PreparedRule):
        return rules
    return prepare_rules(rules)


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
    """把数据库行（含生成列）转换为匹配事实；信号在规则真正需要时才计算。"""
    title = row.get("title") or ""
    return build_facts(
        title,
        row.get("content"),
        title_plain=row.get("title_plain"),
        body_plain=row.get("plain"),
        signals=None,
    )


@dataclass
class RuleHit:
    rule: object
    prepared: PreparedRule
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


def _rule_hit_prepared(prepared: PreparedRule, facts: dict) -> RuleHit | None:
    """规则命中返回依据，未命中返回 None。"""
    title_text = facts.get("title_plain") or ""
    body_text = facts.get("body_plain") or ""
    if prepared.excludes:
        for word in prepared.excludes:
            if word in title_text or word in body_text:
                return None

    scope_texts = _scope_texts(facts, prepared.keyword_scope)
    matched: list[str] = []
    keyword_configured = bool(prepared.keywords)
    keyword_ok = True
    if keyword_configured:
        for raw, key in prepared.keywords:
            if any(key in text for text in scope_texts):
                matched.append(raw)
        if prepared.keyword_mode == "all":
            keyword_ok = len(matched) >= len(prepared.keywords)
        else:
            keyword_ok = len(matched) >= prepared.min_keyword_hits

    thresholds = prepared.thresholds
    if not keyword_configured and not thresholds:
        return None
    # 关键词为必要条件时，未命中关键词就不必再解析正文语义
    if keyword_configured and thresholds and prepared.condition_mode != "any" and not keyword_ok:
        return None

    signals = _ensure_signals(facts) if thresholds else {}
    signal_ok = True
    if thresholds:
        if prepared.signal_mode == "any":
            signal_ok = any(signals.get(name, 0) >= need for name, need in thresholds)
        else:
            signal_ok = all(signals.get(name, 0) >= need for name, need in thresholds)

    if keyword_configured and thresholds:
        if prepared.condition_mode == "any":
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
        shown_matched
        and any(compact(word) in title_text for word in shown_matched)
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
        rule=prepared.rule,
        prepared=prepared,
        title_hit=title_hit,
        keyword_hits=len(shown_matched),
        matched_keywords=matched,
        signals=signals if thresholds else {},
        signal_total=signal_total,
        reason="；".join(reason_parts),
    )


def rule_hit(rule, facts: dict) -> RuleHit | None:
    """规则命中返回依据，未命中返回 None。"""
    if isinstance(rule, PreparedRule):
        return _rule_hit_prepared(rule, facts)
    if not getattr(rule, "enabled", True):
        return None
    return _rule_hit_prepared(prepare_rule(rule), facts)


def _hit_order(hit: RuleHit):
    prepared = hit.prepared
    return (
        -prepared.priority,
        0 if hit.title_hit else 1,
        -hit.keyword_hits,
        -hit.signal_total,
        prepared.id,
    )


def _base_suggestion(hit: RuleHit) -> dict:
    prepared = hit.prepared
    return {
        "rule_id": prepared.id,
        "reason": hit.reason,
        "priority": prepared.priority,
        "title_hit": hit.title_hit,
        "keyword_hits": hit.keyword_hits,
        "signal_total": hit.signal_total,
        "auto": prepared.auto_fill,
    }


def suggest_from_facts(facts: dict, rules) -> dict:
    """根据事实与规则返回平台/类型/专栏建议。"""
    prepared = _as_prepared(rules)
    hits: list[RuleHit] = []
    group_best: dict[str, RuleHit] = {}
    for item in prepared:
        hit = _rule_hit_prepared(item, facts)
        if hit is None:
            continue
        group = item.exclusive_group
        if group:
            current = group_best.get(group)
            if current is None or _hit_order(hit) < _hit_order(current):
                group_best[group] = hit
        hits.append(hit)
    if group_best:
        hits = [
            hit for hit in hits
            if not hit.prepared.exclusive_group
            or group_best.get(hit.prepared.exclusive_group) is hit
        ]

    platform_hits: list[tuple[RuleHit, object]] = []
    type_candidates: list[tuple[RuleHit, object]] = []
    best_columns: dict[int, tuple[RuleHit, object]] = {}
    for hit in hits:
        item = hit.prepared
        if item.platform is not None:
            platform_hits.append((hit, item.platform))
        for tag in item.tags:
            kind = int(getattr(tag, "kind", 0) or 0)
            if kind == 2:
                type_candidates.append((hit, tag))
            elif kind == 3:
                tag_id = int(getattr(tag, "id", 0) or 0)
                current = best_columns.get(tag_id)
                if current is None or _hit_order(hit) < _hit_order(current[0]):
                    best_columns[tag_id] = (hit, tag)

    platform = None
    if platform_hits:
        best_hit, target_platform = min(
            platform_hits,
            key=lambda pair: (
                _hit_order(pair[0]), str(getattr(pair[1], "code", "") or "")
            ),
        )
        platform = dict(_base_suggestion(best_hit))
        platform.update({
            "code": target_platform.code,
            "value": target_platform.code,
            "key": target_platform.code,
            "label": target_platform.name or target_platform.code,
            "doctype_label": _platform_doctype(target_platform),
            "color": target_platform.color or "",
            "icon": target_platform.icon or "bi-tv",
        })

    type_sug = None
    if type_candidates:
        best_hit, best_tag = min(
            type_candidates,
            key=lambda pair: (
                _hit_order(pair[0]), int(getattr(pair[1], "id", 0) or 0)
            ),
        )
        type_sug = dict(_base_suggestion(best_hit))
        type_sug.update({
            "tag_id": int(best_tag.id),
            "name": best_tag.name or "",
            "kind": 2,
        })

    columns = []
    ordered_columns = sorted(
        best_columns.items(),
        key=lambda pair: (
            _hit_order(pair[1][0]), int(getattr(pair[1][1], "id", 0) or 0)
        ),
    )
    for _tag_id, (hit, tag) in ordered_columns:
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
) -> dict:
    prepared = prepare_rules(rules)
    facts = build_facts(title, content, signals=None)
    return suggest_from_facts(facts, prepared)


def suggest_doc_row(row: dict, rules, *, need_signals=None) -> dict:
    prepared = _as_prepared(rules)
    if need_signals is None:
        need_signals = any(item.thresholds for item in prepared)
    facts = facts_from_row(row, need_signals=need_signals)
    return suggest_from_facts(facts, prepared)


def load_rules(*, auto_only: bool = False):
    """读取启用规则；调用方应按请求复用返回列表。"""
    from core.models import TagRule

    qs = (
        TagRule.objects.filter(enabled=True)
        .select_related("tag", "platform")
        .prefetch_related("target_tags")
        .order_by("-priority", "id")
    )
    if auto_only:
        qs = qs.filter(auto_fill=True)
    return list(qs)


def prefilter_queryset(queryset, rules):
    """按规则关键词做数据库预筛，返回包含全部可能命中稿件的超集。

    仅当每条规则都必须命中至少一个关键词时才启用；只要存在可凭语义信号
    单独命中的规则，就退回原查询集，避免漏稿。PG 上复用检索同口径的
    C collation 表达式与 trgm 索引。
    """
    prepared = _as_prepared(rules)
    if not prepared:
        return queryset.none()
    for item in prepared:
        can_match_without_keywords = bool(item.thresholds) and (
            not item.keywords or item.condition_mode == "any"
        )
        if can_match_without_keywords or not item.keywords:
            return queryset
    from core import search_index

    annotations = search_index.kw_annotations("")
    if annotations:
        existing = getattr(queryset.query, "annotations", {}) or {}
        missing = {key: value for key, value in annotations.items() if key not in existing}
        if missing:
            queryset = queryset.annotate(**missing)
    combined = None
    for item in prepared:
        rule_q = None
        for _raw, key in item.keywords:
            piece = search_index.kw_predicate(key, item.keyword_scope)
            rule_q = piece if rule_q is None else (rule_q | piece)
        if rule_q is not None:
            combined = rule_q if combined is None else (combined | rule_q)
    if combined is None:
        return queryset
    return queryset.filter(combined)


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


def preview_docs(docs, rules, *, existing_tags=None) -> list[dict]:
    """对一组稿件行给出归类预览（不写库）。

    ``docs`` 为含 id/title/title_plain/plain/platform_id 的字典列表；
    需要语义信号时调用方应同时带上 content。
    """
    from core import platforms as platform_service

    prepared = prepare_rules(rules)
    need_signals = any(item.thresholds for item in prepared)
    platform_map = platform_service.platform_map()
    doc_ids = [int(doc["id"]) for doc in docs]
    if existing_tags is None:
        existing_tags = tag_map_for_docs(doc_ids)
    rows = []
    for doc in docs:
        doc_id = int(doc["id"])
        facts = facts_from_row(doc, need_signals=need_signals)
        suggestion = suggest_from_facts(facts, prepared)
        current_info = platform_service.platform_for_doc(
            doc.get("platform_id"), platform_map)
        tags = existing_tags.get(doc_id, [])
        current_types = [tag for tag in tags if tag["kind"] == 2]
        current_columns = [tag for tag in tags if tag["kind"] == 3]
        rows.append({
            "id": doc_id,
            "title": doc.get("title") or "",
            "platform": {
                "current": current_info["code"],
                "current_code": current_info["code"],
                "current_label": current_info["name"],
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

    if not getattr(rule, "enabled", True):
        return 0, []
    prepared_list = prepare_rules([rule])
    if not prepared_list:
        return 0, []
    prepared = prepared_list[0]
    need_signals = bool(prepared.thresholds)
    fields = ["id", "title", "title_plain", "plain"]
    if need_signals:
        fields.append("content")
    queryset = prefilter_queryset(Doc.objects.filter(deleted_at__isnull=True), prepared_list)
    total = 0
    samples: list[dict] = []
    for row in queryset.values(*fields).iterator(chunk_size=500):
        facts = facts_from_row(row, need_signals=need_signals)
        hit = _rule_hit_prepared(prepared, facts)
        if hit is None:
            continue
        total += 1
        if len(samples) < limit:
            samples.append({
                "id": int(row["id"]),
                "title": row.get("title") or "",
                "reason": hit.reason,
            })
    return total, samples


def scan_docs_for_rules(
    queryset,
    rules,
    *,
    limit: int = 30,
    apply_platform: bool = True,
    apply_type: bool = True,
    apply_columns: bool = True,
    fill_type_only: bool = True,
    prefilter: bool = True,
):
    """流式扫描查询集，返回预览样本与总命中/变更统计（不写库）。"""
    from core import platforms as platform_service

    prepared = prepare_rules(rules)
    if not prepared:
        return {
            "rows": [], "scanned_count": 0, "changed_count": 0, "sample": [],
        }
    need_signals = any(item.thresholds for item in prepared)
    platform_map = platform_service.platform_map()
    fields = ["id", "title", "title_plain", "plain", "platform_id"]
    if need_signals:
        fields.append("content")
    if prefilter:
        queryset = prefilter_queryset(queryset, prepared)
    scanned = 0
    changed_count = 0
    sample: list[dict] = []

    def process_chunk(rows: list[dict]):
        nonlocal scanned, changed_count
        existing = tag_map_for_docs([int(row["id"]) for row in rows])
        for row in rows:
            scanned += 1
            doc_id = int(row["id"])
            facts = facts_from_row(row, need_signals=need_signals)
            suggestion = suggest_from_facts(facts, prepared)
            current_info = platform_service.platform_for_doc(
                row.get("platform_id"), platform_map)
            suggested = suggestion["platform"]
            platform_changed = bool(
                apply_platform
                and suggested
                and suggested.get("code") != current_info["code"]
            )
            tags = existing.get(doc_id, [])
            current_types = [tag for tag in tags if tag["kind"] == 2]
            type_suggested = suggestion["type"]
            type_diff = bool(
                type_suggested
                and (
                    not current_types
                    or current_types[0]["id"] != type_suggested["tag_id"]
                )
            )
            type_changed = bool(
                apply_type and type_diff
                and (not fill_type_only or not current_types)
            )
            current_column_ids = {
                tag["id"] for tag in tags if tag["kind"] == 3
            }
            column_new = (
                [
                    item for item in suggestion["columns"]
                    if item["tag_id"] not in current_column_ids
                ]
                if apply_columns else []
            )
            if platform_changed or type_changed or column_new:
                changed_count += 1
                if len(sample) < limit:
                    sample.append({
                        "id": doc_id,
                        "title": row.get("title") or "",
                        "platform": platform_changed,
                        "type": type_changed,
                        "columns": [item["name"] for item in column_new],
                    })

    buffer: list[dict] = []
    for row in queryset.values(*fields).iterator(chunk_size=500):
        buffer.append(row)
        if len(buffer) >= 500:
            process_chunk(buffer)
            buffer = []
    if buffer:
        process_chunk(buffer)
    return {
        "rows": [],
        "scanned_count": scanned,
        "changed_count": changed_count,
        "sample": sample,
    }


def _bulk_create_links(pairs: list[tuple[int, int]]) -> None:
    from core.models import DocTag

    for start in range(0, len(pairs), 1000):
        chunk = pairs[start:start + 1000]
        DocTag.objects.bulk_create(
            [DocTag(doc_id=doc_id, tag_id=tag_id) for doc_id, tag_id in chunk],
            ignore_conflicts=True,
        )


def apply_classification(
    doc_ids,
    rules,
    *,
    apply_platform: bool = True,
    apply_type: bool = True,
    apply_columns: bool = True,
    fill_type_only: bool = True,
) -> dict:
    """按规则批量归类并写库，返回变更统计。

    只补齐/追加，不删除已有专栏；类型标签在非仅补齐模式下替换旧类型；
    平台仅在有规则建议且与当前不同时才更新。分块读取、分块写入。
    """
    from django.db import transaction
    from core.models import Doc, DocTag, Tag

    doc_ids = [int(doc_id) for doc_id in doc_ids if int(doc_id or 0) > 0]
    prepared = prepare_rules(rules)
    summary = {
        "scanned": 0,
        "platform_changed": 0,
        "type_changed": 0,
        "columns_added": 0,
    }
    if not doc_ids or not prepared:
        return summary

    need_signals = any(item.thresholds for item in prepared)
    fields = ["id", "title", "title_plain", "plain", "platform_id"]
    if need_signals:
        fields.append("content")
    platform_updates: dict[int, list[int]] = {}
    type_replacements: list[int] = []
    type_links: list[tuple[int, int]] = []
    column_links: list[tuple[int, int]] = []

    for chunk_start in range(0, len(doc_ids), 500):
        chunk = doc_ids[chunk_start:chunk_start + 500]
        rows = list(Doc.objects.filter(id__in=chunk).values(*fields))
        rows_by_id = {int(row["id"]): row for row in rows}
        existing_tags = tag_map_for_docs(chunk)
        for doc_id in chunk:
            row = rows_by_id.get(doc_id)
            if row is None:
                continue
            summary["scanned"] += 1
            facts = facts_from_row(row, need_signals=need_signals)
            suggestion = suggest_from_facts(facts, prepared)
            tags = existing_tags.get(doc_id, [])
            current_types = [tag for tag in tags if tag["kind"] == 2]
            current_columns = {tag["id"] for tag in tags if tag["kind"] == 3}

            if apply_platform and suggestion["platform"]:
                new_value = str(suggestion["platform"]["code"])
                if new_value != str(row.get("platform_id") or ""):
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
            for start in range(0, len(ids), 2000):
                count = Doc.objects.filter(
                    id__in=ids[start:start + 2000]
                ).update(platform_id=value)
                summary["platform_changed"] += int(count or 0)
        if type_replacements:
            type_tag_ids = list(Tag.objects.filter(kind=2).values_list("id", flat=True))
            if type_tag_ids:
                for start in range(0, len(type_replacements), 2000):
                    DocTag.objects.filter(
                        doc_id__in=type_replacements[start:start + 2000],
                        tag_id__in=type_tag_ids,
                    ).delete()
        if type_links:
            _bulk_create_links(type_links)
            summary["type_changed"] += len(type_links)
        if column_links:
            _bulk_create_links(column_links)
            summary["columns_added"] += len(column_links)
    return summary
