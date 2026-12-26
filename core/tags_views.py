"""标签三维：平台标签管理 + 类型/专栏标签管理（对应旧站 tags.asp 的规范子集）。

- 平台标签存于 platforms 表，以字符串编码为主键；本模块维护新增、编辑、
  停用、删除保护、迁移以及计分与输出标签配置。
- 类型标签（kind=2）每稿仅 1 个；专栏标签（kind=3）可多值。
- 写入使用 ORM 与事务；历史遗留的「无效分类」「一稿多类型」提供可重复执行的修复动作。
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
import re
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count, Min
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse

from core.decorators import require_perm
from core.forms import (
    PlatformForm,
    TagCleanupForm,
    TagForm,
    TagRuleForm,
    TagScopeForm,
    SCOPE_DATE_FIELDS,
    SCOPE_DEFAULT_LIMIT,
    norm_scope_date_field as _norm_date_field,
)
from core.models import Doc, DocTag, Platform, Tag, TagRule
from core.tagconfig import PALETTE, tag_color
from core.common import PAGE_SIZE, paginate, parse_date, to_int
from core import doc_classify, platforms as platform_service, rbac, syslog

_TAG_KIND_LABELS = {2: "类型", 3: "专栏", 4: "栏目"}
_PLATFORM_FIELD_LABELS = {
    "name": "名称",
    "color": "配色",
    "icon": "图标",
    "sortno": "排序",
    "enabled": "启用状态",
    "is_default": "默认平台",
    "doctype_label": "输出标签",
    "scorable": "参与计分",
}


def _redirect(view: str = "tags_list", **params):
    path = reverse(view)
    return redirect(f"{path}?{urlencode(params)}" if params else path)


def _rule_label(rule) -> str:
    return (rule.note or "").strip() or ("规则 #%d" % rule.pk)


def _tag_kind_label(kind) -> str:
    return _TAG_KIND_LABELS.get(to_int(kind, 3), "专栏")


def _palette_options():
    return [{"name": name, "value": value} for name, value in PALETTE]


def _scope_from_request(source, *, default_limit: int = SCOPE_DEFAULT_LIMIT) -> dict:
    """解析挂接/补齐/清理共用的数量上限与日期范围。"""
    form = TagScopeForm(source if source is not None else {}, default_limit=default_limit)
    form.is_valid()
    return form.scope()


def _apply_scope(queryset, scope: dict):
    """按数量/日期范围收窄稿件查询集（不排序、不切片）。"""
    date_field = _norm_date_field(scope.get("date_field"))
    start = parse_date(scope.get("date_from"))
    end = parse_date(scope.get("date_to"))
    if start:
        queryset = queryset.filter(
            **{date_field + "__gte": datetime.combine(start, time.min)}
        )
    if end:
        queryset = queryset.filter(
            **{
                date_field + "__lt": datetime.combine(
                    end + timedelta(days=1), time.min
                )
            }
        )
    return queryset


def _scoped_queryset(queryset, scope: dict, *, order: str = "-id"):
    """先过滤范围再排序；有数量上限时截取最近 N 篇。"""
    queryset = _apply_scope(queryset, scope)
    if order:
        queryset = queryset.order_by(order)
    limit = int(scope.get("limit") or 0)
    if limit > 0:
        queryset = queryset[:limit]
    return queryset

@login_required
def tag_list(request):
    user = request.user
    denied = require_perm(request, "tags.manage", raise_exception=True)
    if denied:
        return denied

    kw = (request.GET.get("kw") or "").strip()
    kd = to_int(request.GET.get("kd"), 0)
    if kd not in (2, 3):
        kd = 0
    page = max(1, to_int(request.GET.get("page"), 1))

    queryset = Tag.objects.exclude(kind=4)
    if kw:
        queryset = queryset.filter(name__icontains=kw)
    if kd:
        queryset = queryset.filter(kind=kd)

    tags, page, total_pages, total = paginate(queryset.order_by("kind", "id"), page, PAGE_SIZE)

    usage: dict[int, int] = {}
    if tags:
        ids = [t.id for t in tags]
        usage = {
            row["tag_id"]: row["n"]
            for row in (
                DocTag.objects.filter(tag_id__in=ids)
                .values("tag_id")
                .annotate(n=Count("doc_id", distinct=True))
            )
        }

    rows = [
        {
            "id": tag.id,
            "name": tag.name or "",
            "color": tag_color(tag.color),
            "kind": to_int(tag.kind, 3) if to_int(tag.kind, 3) in (2, 3) else 3,
            "usage": usage.get(tag.id, 0),
        }
        for tag in tags
    ]

    error_messages = {
        "name": "标签名称不能为空",
        "long": "标签名称不能超过 50 字",
        "dup": "同名标签已存在，请换个名称",
        "missing": "未指定标签",
        "fail": "操作失败，请重试",
    }
    msg = error_messages.get((request.GET.get("err") or "").strip(), "")

    added = (request.GET.get("added") or "").strip()[:50]
    ok_msg = f"标签「{added}」已创建。" if added else ""

    page_base = "?" + urlencode({"kw": kw, "kd": kd}) + "&page=" if (kw or kd) else "?page="

    return render(
        request,
        "tags/list.html",
        {
            "active_tab": "list",
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "kw": kw,
            "kd": kd,
            "msg": msg,
            "ok_msg": ok_msg,
            "palette": _palette_options(),
            "page_base": page_base,
        },
    )

def _multi_type_count() -> int:
    return (
        DocTag.objects.filter(tag__kind=2)
        .values("doc_id")
        .annotate(n=Count("tag_id"))
        .filter(n__gt=1)
        .count()
    )


@login_required
def tag_maint(request):
    """平台标签配置与维护。"""
    denied = require_perm(request, "tags.manage", raise_exception=True)
    if denied:
        return denied

    counts = platform_service.usage_counts()
    platforms = []
    for item in platform_service.all_platforms():
        row = dict(item)
        row["doc_count"] = counts.get(item["code"], 0)
        row["doctype_display"] = platform_service.doctype_label(item)
        platforms.append(row)

    fixed_messages = {
        "p_added": "平台已新增。",
        "p_saved": "平台配置已保存。",
        "p_toggled": "平台启用状态已更新。",
        "p_deleted": "平台已删除。",
    }
    ok_msg = fixed_messages.get((request.GET.get("fixed") or "").strip(), "")
    if (request.GET.get("fixed") or "") == "p_migrated":
        ok_msg = "已将该平台的 %s 篇稿件迁移到目标平台，并删除原平台。" % to_int(
            request.GET.get("count"), 0
        )
    error_messages = {
        "p_code": "平台编码需为小写字母开头，由字母、数字、下划线组成（2–32 位）。",
        "p_name": "平台名称不能为空。",
        "p_dup": "平台编码已存在，请更换编码。",
        "p_missing": "平台不存在。",
        "p_default_enabled": "默认平台需保持启用。",
        "p_default_need": "至少保留一个默认平台。",
        "p_default_disable": "默认平台不能停用，请先将其他平台设为默认。",
        "p_default_delete": "默认平台不能删除，请先指定其他默认平台。",
        "p_standard": "标准平台为系统安装默认平台，不能删除或迁移。",
        "p_has_docs": "该平台还有稿件，不能直接删除；请先停用或迁移到其他平台。",
        "p_same": "请选择其他平台作为迁移目标。",
        "p_target_missing": "目标平台不存在。",
        "p_target_disabled": "目标平台已停用，请先启用。",
        "p_fail": "操作失败，请重试。",
    }
    msg = error_messages.get((request.GET.get("err") or "").strip(), "")

    return render(
        request,
        "tags/maint.html",
        {
            "active_tab": "maint",
            "ok_msg": ok_msg,
            "msg": msg,
            "palette": _palette_options(),
            "platforms": platforms,
            "icon_options": [
                {"value": value, "label": label}
                for value, label in platform_service.ICON_OPTIONS
            ],
        },
    )


_PLATFORM_ERROR_CODES = (
    ("平台编码需为", "p_code"),
    ("平台名称不能为空", "p_name"),
    ("平台编码已存在", "p_dup"),
    ("平台不存在", "p_missing"),
    ("默认平台需保持启用", "p_default_enabled"),
    ("至少保留一个默认平台", "p_default_need"),
    ("默认平台不能停用", "p_default_disable"),
    ("默认平台不能删除", "p_default_delete"),
    ("标准平台为系统安装默认平台", "p_standard"),
    ("不能直接删除", "p_has_docs"),
    ("目标平台不存在", "p_target_missing"),
    ("请选择其他平台", "p_same"),
    ("目标平台已停用", "p_target_disabled"),
)


def _platform_error_code(exc: ValueError) -> str:
    text = str(exc)
    for needle, code in _PLATFORM_ERROR_CODES:
        if needle in text:
            return code
    return "p_fail"


def _rule_platform_options() -> list[dict]:
    result = []
    for item in platform_service.all_platforms():
        suffix = "" if item.get("enabled") else "（停用）"
        result.append({
            "key": item["code"],
            "code": item["code"],
            "label": "%s%s" % (item["name"], suffix),
            "value": item["code"],
        })
    return result


def _rule_targets_payload(rule: TagRule | None) -> tuple[str, list[int]]:
    """返回规则当前目标的表单表示：(平台编码, 类型/专栏标签 ID 列表)。"""
    if rule is None:
        return "", []
    platform_code = rule.platform_id or ""
    tag_ids: list[int] = []
    for tag in doc_classify.rule_tags(rule):
        kind = to_int(getattr(tag, "kind", 3), 3)
        if kind in (2, 3):
            tag_id = int(getattr(tag, "id", 0) or 0)
            if tag_id and tag_id not in tag_ids:
                tag_ids.append(tag_id)
    return platform_code, tag_ids


def _rule_condition_summary(rule: TagRule) -> str:
    parts: list[str] = []
    keywords = doc_classify.split_keywords(rule.keywords)
    if keywords:
        scope_label = {"both": "标题+正文", "title": "仅标题", "content": "仅正文"}.get(
            rule.keyword_scope, "标题+正文"
        )
        joined = "、".join(keywords[:4]) + (" 等" if len(keywords) > 4 else "")
        mode_label = "全部" if rule.keyword_mode == "all" else (
            "至少 %d 个" % max(1, int(rule.min_keyword_hits or 1))
        )
        parts.append("关键词（%s，%s）：%s" % (scope_label, mode_label, joined))
    excludes = doc_classify.split_keywords(rule.exclude_keywords)
    if excludes:
        parts.append("排除：" + "、".join(excludes[:4]))
    signal_labels = {"sync": "同期声", "scene": "现场声", "lead": "导语"}
    signal_parts = []
    for name in ("sync", "scene", "lead"):
        need = int(getattr(rule, "min_" + name, 0) or 0)
        if need > 0:
            signal_parts.append("%s≥%d" % (signal_labels[name], need))
    if signal_parts:
        mode_label = "任一" if rule.signal_mode == "any" else "全部"
        parts.append("语义（%s）：%s" % (mode_label, "、".join(signal_parts)))
    if keywords and signal_parts:
        combine_label = "关键词与语义任一满足" if rule.condition_mode == "any" else "关键词与语义全部满足"
        parts.append(combine_label)
    if not parts:
        return "未配置条件"
    if rule.auto_fill:
        parts.append("自动补齐")
    return " · ".join(parts)


def _rule_form_values(raw, rule: TagRule | None = None) -> dict:
    source = raw if raw is not None else {}
    platform_target, tag_ids = _rule_targets_payload(rule)
    type_target = 0
    column_targets: list[int] = []
    if tag_ids:
        kinds = dict(
            Tag.objects.filter(id__in=tag_ids).values_list("id", "kind")
        )
        for tag_id in tag_ids:
            if to_int(kinds.get(tag_id), 0) == 2 and not type_target:
                type_target = tag_id
            elif to_int(kinds.get(tag_id), 0) == 3:
                column_targets.append(tag_id)
    base = {
        "id": int(getattr(rule, "id", 0) or 0),
        "platform_target": platform_target,
        "type_target": type_target,
        "column_targets": column_targets,
        "exclusive_group": getattr(rule, "exclusive_group", "") if rule is not None else "",
        "keywords": getattr(rule, "keywords", "") if rule is not None else "",
        "exclude_keywords": getattr(rule, "exclude_keywords", "") if rule is not None else "",
        "keyword_scope": getattr(rule, "keyword_scope", "both") if rule is not None else "both",
        "keyword_mode": getattr(rule, "keyword_mode", "any") if rule is not None else "any",
        "min_keyword_hits": getattr(rule, "min_keyword_hits", 1) if rule is not None else 1,
        "min_sync": getattr(rule, "min_sync", 0) if rule is not None else 0,
        "min_scene": getattr(rule, "min_scene", 0) if rule is not None else 0,
        "min_lead": getattr(rule, "min_lead", 0) if rule is not None else 0,
        "signal_mode": getattr(rule, "signal_mode", "all") if rule is not None else "all",
        "condition_mode": getattr(rule, "condition_mode", "all") if rule is not None else "all",
        "priority": getattr(rule, "priority", 0) if rule is not None else 0,
        "auto_fill": bool(getattr(rule, "auto_fill", True)) if rule is not None else True,
        "enabled": bool(getattr(rule, "enabled", True)) if rule is not None else True,
        "note": getattr(rule, "note", "") if rule is not None else "",
    }
    if source:
        raw_columns = (
            source.getlist("column_targets")
            if hasattr(source, "getlist")
            else (
                source.get("column_targets")
                if isinstance(source.get("column_targets"), (list, tuple))
                else [source.get("column_targets")]
            )
        )
        base.update({
            "id": int(to_int(source.get("rule_id"), 0) or 0),
            "platform_target": (source.get("platform_target") or "").strip(),
            "type_target": to_int(source.get("type_target"), 0),
            "column_targets": [
                to_int(value, 0) for value in (raw_columns or []) if to_int(value, 0) > 0
            ],
            "exclusive_group": (source.get("exclusive_group") or "").strip()[:40],
            "keywords": source.get("keywords", "") or "",
            "exclude_keywords": source.get("exclude_keywords", "") or "",
            "keyword_scope": source.get("keyword_scope", "both") or "both",
            "keyword_mode": source.get("keyword_mode", "any") or "any",
            "min_keyword_hits": source.get("min_keyword_hits", 1) or 1,
            "min_sync": source.get("min_sync", 0) or 0,
            "min_scene": source.get("min_scene", 0) or 0,
            "min_lead": source.get("min_lead", 0) or 0,
            "signal_mode": source.get("signal_mode", "all") or "all",
            "condition_mode": source.get("condition_mode", "all") or "all",
            "priority": source.get("priority", 0) or 0,
            "auto_fill": source.get("auto_fill") in ("1", 1, True, "on"),
            "enabled": source.get("enabled") in ("1", 1, True, "on"),
            "note": source.get("note", "") or "",
        })
        # 兼容旧的单选 target 提交（旧页面/外部脚本）
        if "platform_target" not in source and "type_target" not in source \
                and "column_targets" not in source and source.get("target"):
            legacy = _parse_rule_target_legacy(source.get("target"))
            if legacy is not None:
                platform_row, legacy_tags = legacy
                base["platform_target"] = platform_row.pk if platform_row is not None else ""
                type_id = 0
                columns = []
                for tag in legacy_tags:
                    if to_int(tag.kind, 3) == 2 and not type_id:
                        type_id = int(tag.id)
                    else:
                        columns.append(int(tag.id))
                base["type_target"] = type_id
                base["column_targets"] = columns
    return base


def _parse_rule_target_legacy(raw: str):
    text = (raw or "").strip()
    if text.startswith("platform:"):
        platform = platform_service.resolve_platform(text.split(":", 1)[1])
        if platform is not None:
            row = Platform.objects.filter(pk=platform["code"]).first()
            if row is not None:
                return row, []
        return None
    if text.startswith("tag:"):
        tag_id = to_int(text.split(":", 1)[1], 0)
        tag = Tag.objects.filter(pk=tag_id, kind__in=(2, 3)).first()
        if tag is not None:
            return None, [tag]
    return None


def _active_rules(only_rule_id: int = 0):
    """本次扫描/补齐使用的启用规则；传入 only_rule_id 时仅处理单条规则。"""
    rules = doc_classify.load_rules()
    if only_rule_id:
        rules = [rule for rule in rules if int(rule.id) == int(only_rule_id)]
    return rules


def _scan_queryset(only_missing: bool, *, rules=None, scope=None):
    queryset = Doc.objects.filter(deleted_at__isnull=True)
    if only_missing:
        classified_ids = DocTag.objects.filter(
            tag_id__in=Tag.objects.filter(kind__in=(2, 3)).values("id")
        ).values_list("doc_id", flat=True).distinct()
        queryset = queryset.exclude(id__in=classified_ids)
    if rules is not None:
        queryset = doc_classify.prefilter_queryset(queryset, rules)
    scope = scope or {
        "limit": 0, "date_field": "submitted_at",
        "date_from": "", "date_to": "", "include_deleted": False,
    }
    return _scoped_queryset(queryset, scope)


@login_required
def tag_rules(request):
    """智能归类：规则维护、测试命中与旧稿按规则补齐。"""
    denied = require_perm(request, "tags.manage", raise_exception=True)
    if denied:
        return denied

    msg = ""
    ok_msg = ""
    form_values = _rule_form_values(None, None)
    edit_rule = None
    editor_open = False
    can_classify = rbac.has_perm(request.user, "docs.tag")
    if request.method == "POST":
        scan_scope = _scope_from_request(request.POST)
    elif (request.GET.get("action") or "") == "scan_preview":
        scan_scope = _scope_from_request(request.GET)
    else:
        scan_scope = _scope_from_request({}, default_limit=SCOPE_DEFAULT_LIMIT)
    only_rule_id = to_int(
        request.POST.get("only_rule")
        if request.method == "POST" else request.GET.get("only_rule"),
        0,
    )
    platform_options = _rule_platform_options()
    tags = list(Tag.objects.filter(kind__in=(2, 3)).order_by("kind", "id"))
    type_options = [tag for tag in tags if to_int(tag.kind, 3) == 2]
    column_options = [tag for tag in tags if to_int(tag.kind, 3) == 3]

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action in ("rule_save", "rule_save_test"):
            rule_form = TagRuleForm(request.POST)
            if not rule_form.is_valid():
                msg = rule_form.first_error
                editor_open = True
                form_values = _rule_form_values(request.POST)
            else:
                payload, target_tag_list = rule_form.build_payload()
                rule_id = to_int(rule_form.cleaned_data.get("rule_id"), 0)
                if rule_id:
                    rule = TagRule.objects.filter(pk=rule_id).first()
                    if rule is not None:
                        before_values = {
                            field: getattr(rule, field) for field in payload
                        }
                        before_targets = set(
                            rule.target_tags.values_list("id", flat=True)
                        )
                        after_targets = {tag.id for tag in target_tag_list}
                        changed_fields = [
                            field for field, value in payload.items()
                            if before_values.get(field) != value
                        ]
                        with transaction.atomic():
                            for field, value in payload.items():
                                setattr(rule, field, value)
                            rule.save()
                            rule.target_tags.set(target_tag_list)
                            if changed_fields or before_targets != after_targets:
                                label = _rule_label(rule)
                                syslog.log_event(
                                    actor=request.user, category="resource",
                                    action="resource.rule.update",
                                    summary="编辑归类规则「%s」" % label,
                                    target_type="tag_rule", target_id=rule.id,
                                    target_label=label,
                                    detail={
                                        "changed_fields": changed_fields,
                                        "targets_before": sorted(before_targets),
                                        "targets_after": sorted(after_targets),
                                        "enabled": bool(rule.enabled),
                                        "priority": rule.priority,
                                    },
                                )
                else:
                    with transaction.atomic():
                        rule = TagRule.objects.create(**payload)
                        rule.target_tags.set(target_tag_list)
                        label = _rule_label(rule)
                        syslog.log_event(
                            actor=request.user, category="resource",
                            action="resource.rule.create",
                            summary="新增归类规则「%s」" % label,
                            target_type="tag_rule", target_id=rule.id,
                            target_label=label,
                            detail={
                                "targets": sorted(tag.id for tag in target_tag_list),
                                "enabled": bool(rule.enabled),
                                "priority": rule.priority,
                            },
                        )
                if action == "rule_save_test":
                    return _redirect("tag_rules", test=rule.id)
                return _redirect("tag_rules", saved=1)
        elif action == "rule_delete":
            rule_id = to_int(request.POST.get("id"), 0)
            if rule_id:
                rule = TagRule.objects.filter(pk=rule_id).first()
                if rule is not None:
                    label = _rule_label(rule)
                    with transaction.atomic():
                        rule.delete()
                        syslog.log_event(
                            actor=request.user, category="resource",
                            action="resource.rule.delete",
                            summary="删除归类规则「%s」" % label,
                            target_type="tag_rule", target_id=rule_id,
                            target_label=label,
                        )
            return _redirect("tag_rules", deleted=1)
        elif action == "scan_apply":
            if not can_classify:
                return _redirect("tag_rules", err="perm", only_rule=only_rule_id)
            rules = _active_rules(only_rule_id)
            if not rules:
                return _redirect("tag_rules", err="norule", only_rule=only_rule_id)
            queryset = _scan_queryset(
                request.POST.get("only_missing") in ("1", "on"),
                rules=rules,
                scope=scan_scope,
            )
            doc_ids = list(queryset.values_list("id", flat=True))
            flag = lambda name: request.POST.get(name) in ("1", "on")  # noqa: E731
            with transaction.atomic():
                summary = doc_classify.apply_classification(
                    doc_ids,
                    rules,
                    apply_platform=flag("apply_platform"),
                    apply_type=flag("apply_type"),
                    apply_columns=flag("apply_columns"),
                    fill_type_only=flag("fill_type_only"),
                )
                if any(summary.values()):
                    rule_text = (
                        _rule_label(rules[0]) if only_rule_id and len(rules) == 1
                        else "全部启用规则"
                    )
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.rule.apply",
                        summary=(
                            "按规则补齐旧稿（%s）：扫描 %d 篇，更新平台 %d 篇、"
                            "类型 %d 篇、追加专栏 %d 条"
                        ) % (
                            rule_text, summary["scanned"],
                            summary["platform_changed"], summary["type_changed"],
                            summary["columns_added"],
                        ),
                        target_type="tag_rule",
                        target_id=only_rule_id or None,
                        target_label=rule_text,
                        detail={
                            "only_rule": only_rule_id or None,
                            "scope": scan_scope,
                            "apply_platform": flag("apply_platform"),
                            "apply_type": flag("apply_type"),
                            "apply_columns": flag("apply_columns"),
                            "fill_type_only": flag("fill_type_only"),
                            "summary": summary,
                        },
                    )
            return _redirect(
                "tag_rules",
                applied=1,
                scanned=summary["scanned"],
                platform=summary["platform_changed"],
                type=summary["type_changed"],
                columns=summary["columns_added"],
                only_rule=only_rule_id,
            )
        else:
            form_values = _rule_form_values(request.POST)
            msg = "未识别的操作。"

    edit_id = to_int(request.GET.get("edit"), 0)
    if edit_id:
        edit_rule = (
            TagRule.objects.filter(pk=edit_id)
            .select_related("tag", "platform")
            .prefetch_related("target_tags")
            .first()
        )
        if edit_rule is not None:
            form_values = _rule_form_values(None, edit_rule)
            editor_open = True

    saved = (request.GET.get("saved") or "") == "1"
    if saved:
        ok_msg = "归类规则已保存。"
    if (request.GET.get("deleted") or "") == "1":
        ok_msg = "归类规则已删除。"
    if (request.GET.get("err") or "") == "perm":
        msg = "当前账号没有批量归类权限，需要「批量挂接标签」权限。"
    if (request.GET.get("err") or "") == "norule":
        msg = "没有可用的归类规则，请先配置规则。"
    if (request.GET.get("applied") or "") == "1":
        ok_msg = (
            "已按规则处理 %s 篇：更新平台 %s 篇、类型标签 %s 篇、追加专栏 %s 条。"
            % (
                to_int(request.GET.get("scanned"), 0),
                to_int(request.GET.get("platform"), 0),
                to_int(request.GET.get("type"), 0),
                to_int(request.GET.get("columns"), 0),
            )
        )

    rules = list(
        TagRule.objects.select_related("tag", "platform")
        .prefetch_related("target_tags")
        .order_by("-priority", "id")
    )
    rule_rows = []
    for rule in rules:
        target_parts = []
        if rule.platform_id and rule.platform is not None:
            suffix = "" if rule.platform.enabled else "（停用）"
            target_parts.append("平台：%s%s" % (rule.platform.name, suffix))
        tag_names = {2: [], 3: []}
        for tag in doc_classify.rule_tags(rule):
            kind = to_int(getattr(tag, "kind", 3), 3)
            if kind in tag_names:
                tag_names[kind].append(tag.name or "")
        if tag_names[2]:
            target_parts.append("类型：" + "、".join(tag_names[2]))
        if tag_names[3]:
            target_parts.append("专栏：" + "、".join(tag_names[3]))
        rule_rows.append({
            "id": rule.id,
            "target": " · ".join(target_parts) or "（未指定目标）",
            "group": rule.exclusive_group,
            "condition": _rule_condition_summary(rule),
            "priority": rule.priority,
            "auto_fill": rule.auto_fill,
            "enabled": rule.enabled,
            "note": rule.note,
        })

    test_rule = None
    test_rule_title = ""
    test_total = 0
    test_samples = []
    test_id = to_int(request.GET.get("test"), 0)
    if test_id:
        test_rule = (
            TagRule.objects.filter(pk=test_id)
            .select_related("tag", "platform")
            .prefetch_related("target_tags")
            .first()
        )
        if test_rule is not None:
            test_rule_title = test_rule.note or "未命名规则"
            test_total, test_samples = doc_classify.scan_rule_matches(test_rule, limit=30)

    scan_flag_default = (
        request.method == "GET" and request.GET.get("action") == "scan_preview"
    )
    scan_options = {
        "apply_platform": request.GET.get("apply_platform") in ("1", "on")
        if scan_flag_default else True,
        "apply_type": request.GET.get("apply_type") in ("1", "on")
        if scan_flag_default else True,
        "apply_columns": request.GET.get("apply_columns") in ("1", "on")
        if scan_flag_default else True,
        "fill_type_only": request.GET.get("fill_type_only") in ("1", "on")
        if scan_flag_default else True,
        "only_missing": request.GET.get("only_missing") in ("1", "on")
        if scan_flag_default else False,
        **scan_scope,
    }
    scan_preview = None
    only_rule_rule = None
    if only_rule_id:
        only_rule_rule = TagRule.objects.select_related("tag").filter(
            pk=only_rule_id
        ).first()
    if request.method == "GET" and request.GET.get("action") == "scan_preview":
        active_rules = _active_rules(only_rule_id)
        if not active_rules:
            if only_rule_id:
                msg = "指定的规则不存在或已停用。"
            else:
                msg = "暂无启用的归类规则，请先配置规则。"
        else:
            scan_preview = doc_classify.scan_docs_for_rules(
                _scan_queryset(
                    scan_options["only_missing"],
                    rules=active_rules,
                    scope=scan_scope,
                ),
                active_rules,
                limit=30,
                apply_platform=scan_options["apply_platform"],
                apply_type=scan_options["apply_type"],
                apply_columns=scan_options["apply_columns"],
                fill_type_only=scan_options["fill_type_only"],
                prefilter=False,
            )

    return render(
        request,
        "tags/rules.html",
        {
            "active_tab": "rules",
            "rules": rule_rows,
            "msg": msg,
            "ok_msg": ok_msg,
            "form": form_values,
            "edit_rule": edit_rule,
            "editor_open": editor_open,
            "type_options": type_options,
            "column_options": column_options,
            "platform_options": platform_options,
            "scope_date_fields": SCOPE_DATE_FIELDS,
            "test_rule": test_rule,
            "test_rule_title": test_rule_title,
            "test_total": test_total,
            "test_samples": test_samples,
            "scan_preview": scan_preview,
            "scan_options": scan_options,
            "only_rule_id": only_rule_id,
            "only_rule_rule": only_rule_rule,
            "can_classify": can_classify,
        },
    )


@login_required
def tag_add(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied

    form = TagForm(request.POST)
    if not form.is_valid():
        return _redirect(err=form.first_error_code)

    try:
        with transaction.atomic():
            tag = form.save()
            label = tag.name or ""
            syslog.log_event(
                actor=request.user, category="resource",
                action="resource.tag.create",
                summary="新增标签「%s」（%s）" % (label, _tag_kind_label(tag.kind)),
                target_type="tag", target_id=tag.id, target_label=label,
                detail={"kind": tag.kind, "color": tag.color},
            )
    except IntegrityError:
        return _redirect(err="dup")
    return _redirect(added=form.cleaned_data["name"])

@login_required
def tag_save(request, tag_id: int):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied

    tag = Tag.objects.filter(pk=tag_id).first()
    if tag is None:
        return _redirect(err="missing")
    kw = (request.POST.get("kw") or "").strip()

    form = TagForm(request.POST, instance=tag)
    if not form.is_valid():
        return _redirect(err=form.first_error_code, kw=kw)

    before = {"name": tag.name, "color": tag.color, "kind": tag.kind}
    try:
        with transaction.atomic():
            updated = form.save()
            changes = []
            if before["name"] != updated.name:
                changes.append("名称「%s」→「%s」" % (before["name"], updated.name))
            if before["color"] != updated.color:
                changes.append("配色 %s → %s" % (before["color"], updated.color))
            if before["kind"] != updated.kind:
                changes.append("分类「%s」→「%s」" % (
                    _tag_kind_label(before["kind"]),
                    _tag_kind_label(updated.kind),
                ))
            if changes:
                label = updated.name or ""
                syslog.log_event(
                    actor=request.user, category="resource",
                    action="resource.tag.update",
                    summary="编辑标签「%s」：%s" % (label, "、".join(changes)),
                    target_type="tag", target_id=updated.id,
                    target_label=label,
                    detail={"before": before, "after": {
                        "name": updated.name, "color": updated.color,
                        "kind": updated.kind,
                    }},
                )
    except IntegrityError:
        return _redirect(err="dup", kw=kw)
    return _redirect(kw=kw)

@login_required
def tag_delete(request, tag_id: int):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied

    tag = Tag.objects.filter(pk=tag_id).first()
    if tag is None:
        return _redirect(err="missing")
    kw = (request.POST.get("kw") or "").strip()

    label = tag.name or ""
    snapshot = {"kind": tag.kind, "color": tag.color}
    with transaction.atomic():
        DocTag.objects.filter(tag_id=tag_id).delete()
        tag.delete()
        syslog.log_event(
            actor=request.user, category="resource",
            action="resource.tag.delete",
            summary="删除标签「%s」" % label,
            target_type="tag", target_id=tag_id, target_label=label,
            detail=snapshot,
        )
    return _redirect(kw=kw)

@login_required
def tag_kindfix(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    with transaction.atomic():
        count = Tag.objects.exclude(kind__in=(2, 3, 4)).update(kind=3)
        if count:
            syslog.log_event(
                actor=request.user, category="resource",
                action="resource.tag.kindfix",
                summary="结构修复：%d 个无效分类标签归一为「专栏」" % count,
                target_type="tag",
                detail={"fixed": count},
            )
    return _redirect("tag_cleanup", fixed="kind")

@login_required
def tag_typefix(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    with transaction.atomic():
        duplicates = list(
            DocTag.objects.filter(tag__kind=2)
            .values("doc_id")
            .annotate(keep=Min("tag_id"), n=Count("tag_id"))
            .filter(n__gt=1)
        )
        removed = 0
        for row in duplicates:
            removed += DocTag.objects.filter(
                doc_id=row["doc_id"], tag__kind=2
            ).exclude(tag_id=row["keep"]).delete()[0]
        if removed:
            syslog.log_event(
                actor=request.user, category="resource",
                action="resource.tag.typefix",
                summary="结构修复：清理 %d 条一稿多类型标签" % removed,
                target_type="tag",
                detail={"removed": removed, "docs": len(duplicates)},
            )
    return _redirect("tag_cleanup", fixed="type")


def _cleanup_scope_queryset(base_queryset, scope: dict):
    """清理/重建的目标稿件：先按范围过滤，有数量上限时取最近 N 篇。"""
    queryset = _apply_scope(base_queryset, scope)
    limit = int(scope.get("limit") or 0)
    if limit > 0:
        ids = list(queryset.order_by("-id").values_list("id", flat=True)[:limit])
        return Doc.objects.filter(id__in=ids).order_by("-id")
    return queryset.order_by("-id")


@login_required
def tag_cleanup(request):
    """统一清理与重建：结构修复、批量清理类型/专栏/平台，再按规则重新挂接。"""
    denied = require_perm(request, "tags.manage", raise_exception=True)
    if denied:
        return denied
    can_classify = rbac.has_perm(request.user, "docs.tag")
    source = request.POST if request.method == "POST" else request.GET
    form = TagCleanupForm(source, default_limit=0)
    form.is_valid()
    action = form.cleaned_data["action"]
    scope = form.scope()
    options = form.options()
    ok_msg = ""
    msg = ""
    fixed_messages = {
        "kind": "无效分类已归一为「专栏」。",
        "type": "一稿多类型标签已清理（每篇稿件保留最早的一条）。",
    }
    ok_msg = fixed_messages.get((request.GET.get("fixed") or "").strip(), "")
    if (request.GET.get("cleaned") or "") == "1":
        bits = []
        type_links = to_int(request.GET.get("type_links"), 0)
        column_links = to_int(request.GET.get("column_links"), 0)
        platform_docs = to_int(request.GET.get("platform_docs"), 0)
        if type_links:
            bits.append("清除类型标签关联 %d 条" % type_links)
        if column_links:
            bits.append("清除专栏标签关联 %d 条" % column_links)
        if platform_docs:
            bits.append("重置平台 %d 篇" % platform_docs)
        if (request.GET.get("rebuild") or "") == "1":
            bits.append(
                "按规则重建：扫描 %d 篇、更新平台 %d 篇、类型 %d 篇、专栏 %d 条"
                % (
                    to_int(request.GET.get("scanned"), 0),
                    to_int(request.GET.get("platform"), 0),
                    to_int(request.GET.get("type"), 0),
                    to_int(request.GET.get("columns"), 0),
                )
            )
        ok_msg = "清理完成：" + ("；".join(bits) or "未产生变更") + "。"

    base_queryset = Doc.objects.all()
    if not scope.get("include_deleted"):
        base_queryset = base_queryset.filter(deleted_at__isnull=True)
    default_platform = platform_service.default_platform()
    default_code = default_platform["code"]
    type_tag_ids = list(Tag.objects.filter(kind=2).values_list("id", flat=True))
    column_tag_ids = list(Tag.objects.filter(kind=3).values_list("id", flat=True))

    preview = None
    if action == "cleanup_preview":
        target_qs = _cleanup_scope_queryset(base_queryset, scope)
        preview = {
            "docs": target_qs.count(),
            "type_links": DocTag.objects.filter(
                doc_id__in=target_qs.values("id"), tag_id__in=type_tag_ids
            ).count() if type_tag_ids else 0,
            "column_links": DocTag.objects.filter(
                doc_id__in=target_qs.values("id"), tag_id__in=column_tag_ids
            ).count() if column_tag_ids else 0,
            "platform_docs": target_qs.exclude(
                platform_service.doc_filter(default_platform)
            ).count(),
            "default_platform_name": default_platform["name"],
            "sample": list(target_qs.values("id", "title")[:20]),
        }

    if request.method == "POST" and action == "cleanup_apply":
        if not any(
            options[key]
            for key in ("clear_type", "clear_columns", "reset_platform", "rebuild")
        ):
            msg = "请至少选择一项清理或重建操作。"
        elif options["rebuild"] and not can_classify:
            msg = "当前账号没有批量归类权限，不能执行按规则重建。"
        else:
            target_qs = _cleanup_scope_queryset(base_queryset, scope)
            type_links = 0
            column_links = 0
            platform_docs = 0
            rebuild_summary = {
                "scanned": 0, "platform_changed": 0,
                "type_changed": 0, "columns_added": 0,
            }
            with transaction.atomic():
                if options["clear_columns"] and column_tag_ids:
                    column_links = DocTag.objects.filter(
                        doc_id__in=target_qs.values("id"),
                        tag_id__in=column_tag_ids,
                    ).delete()[0]
                if options["clear_type"] and type_tag_ids:
                    type_links = DocTag.objects.filter(
                        doc_id__in=target_qs.values("id"),
                        tag_id__in=type_tag_ids,
                    ).delete()[0]
                if options["reset_platform"]:
                    platform_docs = target_qs.order_by().update(platform_id=default_code)
                if options["rebuild"]:
                    rules = doc_classify.load_rules()
                    if rules:
                        rebuild_qs = doc_classify.prefilter_queryset(
                            target_qs.order_by(), rules
                        )
                        doc_ids = list(
                            rebuild_qs.values_list("id", flat=True)
                        )
                        rebuild_summary = doc_classify.apply_classification(
                            doc_ids,
                            rules,
                            apply_platform=True,
                            apply_type=True,
                            apply_columns=True,
                            fill_type_only=not options["clear_type"],
                        )
                if (type_links or column_links or platform_docs
                        or any(rebuild_summary.values())):
                    parts = []
                    if column_links:
                        parts.append("清除专栏关联 %d 条" % column_links)
                    if type_links:
                        parts.append("清除类型关联 %d 条" % type_links)
                    if platform_docs:
                        parts.append("重置平台 %d 篇" % platform_docs)
                    if options["rebuild"] and rules:
                        parts.append(
                            "按规则重建：扫描 %d 篇、更新平台 %d 篇、类型 %d 篇、专栏 %d 条"
                            % (
                                rebuild_summary["scanned"],
                                rebuild_summary["platform_changed"],
                                rebuild_summary["type_changed"],
                                rebuild_summary["columns_added"],
                            )
                        )
                    syslog.log_event(
                        actor=request.user, category="resource",
                        action="resource.tag.cleanup",
                        summary="清理与重建：%s" % "；".join(parts),
                        target_type="tag",
                        detail={
                            "scope": scope,
                            "options": options,
                            "type_links": type_links,
                            "column_links": column_links,
                            "platform_docs": platform_docs,
                            "rebuild": rebuild_summary,
                        },
                    )
            return _redirect(
                "tag_cleanup",
                cleaned=1,
                type_links=type_links,
                column_links=column_links,
                platform_docs=platform_docs,
                rebuild=1 if options["rebuild"] else 0,
                scanned=rebuild_summary["scanned"],
                platform=rebuild_summary["platform_changed"],
                type=rebuild_summary["type_changed"],
                columns=rebuild_summary["columns_added"],
            )

    bad_kind = Tag.objects.exclude(kind__in=(2, 3, 4)).count()
    multi_type = _multi_type_count()
    typed_docs = DocTag.objects.filter(tag__kind=2).values("doc_id").distinct().count()
    column_links_all = DocTag.objects.filter(tag__kind=3).count()

    return render(
        request,
        "tags/cleanup.html",
        {
            "active_tab": "cleanup",
            "ok_msg": ok_msg,
            "msg": msg,
            "scope": scope,
            "scope_date_fields": SCOPE_DATE_FIELDS,
            "options": options,
            "preview": preview,
            "bad_kind": bad_kind,
            "multi_type": multi_type,
            "typed_docs": typed_docs,
            "column_links_all": column_links_all,
            "default_platform_name": default_platform["name"],
            "can_classify": can_classify,
        },
    )

@login_required
def tag_platform_add(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    form = PlatformForm(request.POST)
    if not form.is_valid():
        return _redirect("tag_maint", err=form.first_error_code)
    try:
        with transaction.atomic():
            row = platform_service.create_platform(form.cleaned_data)
            label = row.get("name") or form.cleaned_data.get("name") or row.get("code") or ""
            syslog.log_event(
                actor=request.user, category="resource",
                action="resource.platform.create",
                summary="新增平台「%s」" % label,
                target_type="platform", target_label=label,
                detail={"code": row.get("code", "")},
            )
    except ValueError as exc:
        return _redirect("tag_maint", err=_platform_error_code(exc))
    return _redirect("tag_maint", fixed="p_added")


@login_required
def tag_platform_save(request, code: str):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    form = PlatformForm(request.POST, existing_code=code)
    if not form.is_valid():
        return _redirect("tag_maint", err=form.first_error_code)
    before = platform_service.platform_map().get(code) or {}
    try:
        with transaction.atomic():
            after = platform_service.update_platform(code, form.cleaned_data)
            changes = []
            for field, label_text in _PLATFORM_FIELD_LABELS.items():
                if before.get(field) != after.get(field):
                    changes.append(label_text)
            if changes:
                label = after.get("name") or code
                syslog.log_event(
                    actor=request.user, category="resource",
                    action="resource.platform.update",
                    summary="编辑平台「%s」：%s" % (label, "、".join(changes)),
                    target_type="platform", target_label=label,
                    detail={"code": code, "changed_fields": changes},
                )
    except ValueError as exc:
        return _redirect("tag_maint", err=_platform_error_code(exc))
    return _redirect("tag_maint", fixed="p_saved")


@login_required
def tag_platform_toggle(request, code: str):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    current = platform_service.platform_map().get(code)
    if current is None:
        return _redirect("tag_maint", err="p_missing")
    data = dict(current)
    data["enabled"] = not bool(current.get("enabled"))
    try:
        with transaction.atomic():
            after = platform_service.update_platform(code, data)
            label = after.get("name") or code
            enabled = bool(after.get("enabled"))
            syslog.log_event(
                actor=request.user, category="resource",
                action="resource.platform.toggle",
                summary="%s平台「%s」" % ("启用" if enabled else "停用", label),
                target_type="platform", target_label=label,
                detail={"code": code, "enabled": enabled},
            )
    except ValueError as exc:
        return _redirect("tag_maint", err=_platform_error_code(exc))
    return _redirect("tag_maint", fixed="p_toggled")


@login_required
def tag_platform_delete(request, code: str):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    current = platform_service.platform_map().get(code) or {}
    try:
        with transaction.atomic():
            platform_service.delete_platform(code)
            label = current.get("name") or code
            syslog.log_event(
                actor=request.user, category="resource",
                action="resource.platform.delete",
                summary="删除平台「%s」" % label,
                target_type="platform", target_label=label,
                detail={"code": code},
            )
    except ValueError as exc:
        return _redirect("tag_maint", err=_platform_error_code(exc))
    return _redirect("tag_maint", fixed="p_deleted")


@login_required
def tag_platform_migrate(request, code: str):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    target = (request.POST.get("target") or "").strip()
    platforms = platform_service.platform_map()
    source_row = platforms.get(code) or {}
    target_row = platforms.get(target) or {}
    try:
        with transaction.atomic():
            count = platform_service.migrate_platform(code, target)
            source_label = source_row.get("name") or code
            target_label = target_row.get("name") or target
            syslog.log_event(
                actor=request.user, category="resource",
                action="resource.platform.migrate",
                summary="迁移平台「%s」：%d 篇稿件移至「%s」" % (
                    source_label, count, target_label
                ),
                target_type="platform", target_label=source_label,
                detail={"source": code, "target": target, "doc_count": count},
            )
    except ValueError as exc:
        return _redirect("tag_maint", err=_platform_error_code(exc))
    return _redirect("tag_maint", fixed="p_migrated", count=count)
