"""标签三维：平台标签管理 + 类型/专栏标签管理（对应旧站 tags.asp 的规范子集）。

- 平台标签存于 platforms 表，以字符串编码为主键；本模块维护新增、编辑、
  停用、删除保护、迁移以及计分与输出标签配置。
- 类型标签（kind=2）每稿仅 1 个；专栏标签（kind=3）可多值。
- 写入使用 ORM 与事务；历史遗留的「无效分类」「一稿多类型」提供可重复执行的修复动作。
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

from django.db import IntegrityError, connection, transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render

from core.decorators import require_perm, role_required
from core.models import Doc, DocTag, Platform, Tag, TagRule
from core.tagconfig import PALETTE, tag_color
from core.common import PAGE_SIZE, paginate, to_int
from core import doc_classify, platforms as platform_service, rbac, search_index

SPACE_RE = re.compile(r"\s+")


def _redirect(path: str = "/tags/", **params):
    return redirect(f"{path}?{urlencode(params)}" if params else path)

def _normalize_col(raw: str | None) -> str:
    """专栏名规范化：去掉用户可能一并粘贴的【】，保留内部空格。"""
    text = (raw or "").strip().replace("【", "").replace("】", "").strip()
    return text[:50]

def _match_pattern(name: str, mode: str) -> str:
    compact = SPACE_RE.sub("", name or "")
    if not compact:
        return ""
    return f"【{compact}】" if mode != "any" else compact

def _attach_queryset(name: str, mode: str):
    pattern = _match_pattern(name, mode)
    if not pattern:
        return Doc.objects.none(), pattern
    # 与检索页同一口径（PG 上 C collation，见 core.search_index）
    annotations = search_index.kw_annotations("")
    queryset = Doc.objects.annotate(**annotations) if annotations else Doc.objects.all()
    return queryset.filter(search_index.kw_predicate(pattern, "")), pattern

def _palette_options():
    return [{"name": name, "value": value} for name, value in PALETTE]

@role_required()
def tag_list(request):
    user = request.user
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied

    kw = (request.GET.get("kw") or "").strip()
    kd = to_int(request.GET.get("kd"), 0)
    if kd not in (2, 3):
        kd = 0
    page = max(1, to_int(request.GET.get("page"), 1))

    queryset = Tag.objects.all()
    if kw:
        queryset = queryset.filter(name__icontains=kw)
    if kd:
        queryset = queryset.filter(kind=kd)

    tags, page, total_pages, total = paginate(queryset.order_by("kind", "id"), page, PAGE_SIZE)

    usage: dict[int, int] = {}
    if tags:
        ids = [t.id for t in tags]
        placeholder = ",".join(["%s"] * len(ids))
        with connection.cursor() as cur:
            cur.execute(
                "SELECT tags_id, COUNT(DISTINCT doc_id) FROM doc_tags "
                f"WHERE tags_id IN ({placeholder}) GROUP BY tags_id",
                ids,
            )
            usage = {int(row[0]): int(row[1]) for row in cur.fetchall()}

    rows = [
        {
            "id": tag.id,
            "name": tag.name or "",
            "color": tag_color(tag.color),
            "kind": 2 if to_int(tag.kind, 3) == 2 else 3,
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

@role_required()
def tag_maint(request):
    """平台标签显示配置与历史数据一致性维护。"""
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied

    counts = platform_service.usage_counts()
    platforms = []
    for item in platform_service.all_platforms():
        row = dict(item)
        row["doc_count"] = counts.get(item["code"], 0)
        row["doctype_display"] = platform_service.doctype_label(item)
        platforms.append(row)

    bad_kind = Tag.objects.exclude(kind__in=(2, 3)).count()
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM ("
            "SELECT dt.doc_id FROM doc_tags dt "
            "INNER JOIN tags t ON t.id = dt.tags_id AND t.kind = 2 "
            "GROUP BY dt.doc_id HAVING COUNT(*) > 1) x"
        )
        multi_type = int(cur.fetchone()[0])

    fixed_messages = {
        "kind": "无效分类已归一为「专栏」。",
        "type": "一稿多类型标签已清理（每稿保留最早的一条）。",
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
            "bad_kind": bad_kind,
            "multi_type": multi_type,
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


def _platform_payload(source) -> dict:
    return {
        "code": source.get("code") if hasattr(source, "get") else "",
        "name": source.get("name", ""),
        "color": source.get("color", ""),
        "icon": source.get("icon", ""),
        "sortno": source.get("sortno", 0),
        "enabled": source.get("enabled"),
        "is_default": source.get("is_default"),
        "doctype_label": source.get("doctype_label", ""),
        "scorable": source.get("scorable"),
    }


def _rule_platform_options() -> list[dict]:
    result = []
    for item in platform_service.all_platforms():
        suffix = "" if item.get("enabled") else "（停用）"
        result.append({
            "key": item["code"],
            "code": item["code"],
            "label": "%s%s" % (item["name"], suffix),
            "value": int(item["legacy_type"]),
        })
    return result


def _rule_target_key(rule: TagRule) -> str:
    if rule.target_kind == TagRule.TARGET_PLATFORM and rule.platform_id:
        return "platform:%s" % rule.platform_id
    return "tag:%d" % int(rule.tag_id or 0)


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


def _parse_rule_target(raw: str):
    text = (raw or "").strip()
    if text.startswith("platform:"):
        platform = platform_service.resolve_platform(text.split(":", 1)[1])
        if platform is not None:
            row = Platform.objects.filter(pk=platform["code"]).first()
            if row is not None:
                return TagRule.TARGET_PLATFORM, None, row
        return None
    if text.startswith("tag:"):
        tag_id = to_int(text.split(":", 1)[1], 0)
        tag = Tag.objects.filter(pk=tag_id, kind__in=(2, 3)).first()
        if tag is not None:
            return TagRule.TARGET_TAG, tag, None
    return None


def _rule_form_values(raw, rule: TagRule | None = None) -> dict:
    source = raw if raw is not None else {}
    base = {
        "id": int(getattr(rule, "id", 0) or 0),
        "target": _rule_target_key(rule) if rule is not None else "tag:",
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
        base.update({
            "id": int(to_int(source.get("rule_id"), 0) or 0),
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
            "target": source.get("target", "tag:") or "tag:",
        })
    return base


def _scan_queryset(only_missing: bool):
    queryset = Doc.objects.filter(deleted_at__isnull=True).order_by("id")
    if only_missing:
        classified_ids = DocTag.objects.filter(
            tag_id__in=Tag.objects.filter(kind__in=(2, 3)).values("id")
        ).values_list("doc_id", flat=True).distinct()
        queryset = queryset.exclude(id__in=classified_ids)
    return queryset


@role_required()
def tag_rules(request):
    """智能归类：规则维护、测试命中与旧稿按规则补齐。"""
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied

    msg = ""
    ok_msg = ""
    form_values = _rule_form_values(None, None)
    edit_rule = None
    editor_open = False
    can_classify = (
        rbac.has_perm(request.user, "tags.attach")
        or rbac.has_perm(request.user, "docs.tag")
    )
    platform_options = _rule_platform_options()
    tags = list(Tag.objects.filter(kind__in=(2, 3)).order_by("kind", "id"))
    target_options = [
        {"key": "platform:%s" % item["key"], "label": "平台：%s" % item["label"]}
        for item in platform_options
    ]
    target_options.extend(
        [
            {
                "key": "tag:%d" % tag.id,
                "label": "%s：%s" % ("类型" if to_int(tag.kind, 3) == 2 else "专栏", tag.name),
            }
            for tag in tags
        ]
    )
    target_keys = {item["key"] for item in target_options}
    if form_values["target"] not in target_keys and target_options:
        form_values["target"] = target_options[0]["key"]

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "rule_save":
            values = _rule_form_values(request.POST)
            target = _parse_rule_target(values["target"])
            keywords = doc_classify.split_keywords(values["keywords"])
            thresholds = [
                int(values.get(key) or 0)
                for key in ("min_sync", "min_scene", "min_lead")
            ]
            if target is None:
                msg = "请选择规则目标（平台或标签）。"
                editor_open = True
            elif not keywords and not any(threshold > 0 for threshold in thresholds):
                msg = "规则至少需要填写关键词，或设置至少一个语义信号阈值。"
                editor_open = True
            else:
                kind, tag, platform_row = target
                rule_id = to_int(request.POST.get("rule_id"), 0)
                payload = {
                    "target_kind": kind,
                    "tag": tag,
                    "platform": platform_row,
                    "keywords": values["keywords"].strip(),
                    "exclude_keywords": values["exclude_keywords"].strip(),
                    "keyword_scope": values["keyword_scope"]
                    if values["keyword_scope"] in ("both", "title", "content") else "both",
                    "keyword_mode": values["keyword_mode"]
                    if values["keyword_mode"] in ("any", "all") else "any",
                    "min_keyword_hits": max(1, min(50, int(to_int(values["min_keyword_hits"], 1) or 1))),
                    "min_sync": max(0, min(99, int(to_int(values["min_sync"], 0) or 0))),
                    "min_scene": max(0, min(99, int(to_int(values["min_scene"], 0) or 0))),
                    "min_lead": max(0, min(99, int(to_int(values["min_lead"], 0) or 0))),
                    "signal_mode": values["signal_mode"]
                    if values["signal_mode"] in ("any", "all") else "all",
                    "condition_mode": values["condition_mode"]
                    if values["condition_mode"] in ("any", "all") else "all",
                    "priority": int(to_int(values["priority"], 0) or 0),
                    "auto_fill": bool(values["auto_fill"]),
                    "enabled": bool(values["enabled"]),
                    "note": str(values["note"] or "")[:120],
                }
                if rule_id:
                    rule = TagRule.objects.filter(pk=rule_id).first()
                    if rule is not None:
                        for field, value in payload.items():
                            setattr(rule, field, value)
                        rule.save()
                else:
                    TagRule.objects.create(**payload)
                return _redirect("/tags/rules/", saved=1)
        elif action == "rule_delete":
            rule_id = to_int(request.POST.get("id"), 0)
            if rule_id:
                TagRule.objects.filter(pk=rule_id).delete()
            return _redirect("/tags/rules/", deleted=1)
        elif action == "scan_apply":
            if not can_classify:
                return _redirect("/tags/rules/", err="perm")
            rules = doc_classify.load_rules()
            queryset = _scan_queryset(request.POST.get("only_missing") in ("1", "on"))
            doc_ids = list(queryset.values_list("id", flat=True))
            summary = doc_classify.apply_classification(
                doc_ids,
                rules,
                apply_platform=request.POST.get("apply_platform") in ("1", "on"),
                apply_type=request.POST.get("apply_type") in ("1", "on"),
                apply_columns=request.POST.get("apply_columns") in ("1", "on"),
                fill_type_only=request.POST.get("fill_type_only") in ("1", "on"),
            )
            return _redirect(
                "/tags/rules/",
                applied=1,
                scanned=summary["scanned"],
                platform=summary["platform_changed"],
                type=summary["type_changed"],
                columns=summary["columns_added"],
            )
        else:
            form_values = _rule_form_values(request.POST)
            msg = "未识别的操作。"

    edit_id = to_int(request.GET.get("edit"), 0)
    if edit_id:
        edit_rule = TagRule.objects.filter(pk=edit_id).select_related("tag", "platform").first()
        if edit_rule is not None:
            form_values = _rule_form_values(None, edit_rule)
            editor_open = True

    saved = (request.GET.get("saved") or "") == "1"
    if saved:
        ok_msg = "归类规则已保存。"
    if (request.GET.get("deleted") or "") == "1":
        ok_msg = "归类规则已删除。"
    if (request.GET.get("err") or "") == "perm":
        msg = "当前账号没有批量归类权限（需要「旧稿批量挂接标签」或「批量挂接标签」权限）。"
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
        TagRule.objects.select_related("tag", "platform").order_by("-priority", "id")
    )
    rule_rows = []
    for rule in rules:
        if rule.target_kind == TagRule.TARGET_PLATFORM:
            target_platform = rule.platform
            target_name = target_platform.name if target_platform else "（平台已删除）"
            suffix = "（停用）" if target_platform and not target_platform.enabled else ""
            target_label = "平台：%s%s" % (target_name, suffix)
        else:
            tag = rule.tag
            target_name = tag.name if tag is not None else "（标签已删除）"
            target_label = "%s：%s" % (
                "类型" if tag is not None and to_int(tag.kind, 3) == 2 else "专栏",
                target_name,
            )
        rule_rows.append({
            "id": rule.id,
            "target": target_label,
            "condition": _rule_condition_summary(rule),
            "priority": rule.priority,
            "auto_fill": rule.auto_fill,
            "enabled": rule.enabled,
            "note": rule.note,
        })

    test_rule = None
    test_total = 0
    test_samples = []
    test_id = to_int(request.GET.get("test"), 0)
    if test_id:
        test_rule = TagRule.objects.filter(pk=test_id).select_related("tag", "platform").first()
        if test_rule is not None:
            test_total, test_samples = doc_classify.scan_rule_matches(test_rule, limit=30)

    scan_options = {
        "apply_platform": request.GET.get("apply_platform") in ("1", "on")
        if request.method == "GET" and request.GET.get("action") == "scan_preview"
        else True,
        "apply_type": request.GET.get("apply_type") in ("1", "on")
        if request.method == "GET" and request.GET.get("action") == "scan_preview"
        else True,
        "apply_columns": request.GET.get("apply_columns") in ("1", "on")
        if request.method == "GET" and request.GET.get("action") == "scan_preview"
        else True,
        "fill_type_only": request.GET.get("fill_type_only") in ("1", "on")
        if request.method == "GET" and request.GET.get("action") == "scan_preview"
        else True,
        "only_missing": request.GET.get("only_missing") in ("1", "on")
        if request.method == "GET" and request.GET.get("action") == "scan_preview"
        else False,
    }
    scan_preview = None
    if request.method == "GET" and request.GET.get("action") == "scan_preview":
        active_rules = doc_classify.load_rules()
        if not active_rules:
            msg = "暂无启用的归类规则，请先新建规则。"
        else:
            scan_preview = doc_classify.scan_docs_for_rules(
                _scan_queryset(scan_options["only_missing"]),
                active_rules,
                limit=30,
                apply_platform=scan_options["apply_platform"],
                apply_type=scan_options["apply_type"],
                apply_columns=scan_options["apply_columns"],
                fill_type_only=scan_options["fill_type_only"],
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
            "target_options": target_options,
            "platform_options": platform_options,
            "test_rule": test_rule,
            "test_total": test_total,
            "test_samples": test_samples,
            "scan_preview": scan_preview,
            "scan_options": scan_options,
            "can_classify": can_classify,
        },
    )


@role_required()
def tag_attach(request):
    """旧稿专栏标签化：按关键字或【标记】预览匹配，确认后批量挂接。"""
    denied = require_perm(request, "tags.attach")
    if denied:
        return denied

    name = _normalize_col(request.GET.get("name"))
    mode = "any" if (request.GET.get("mode") or "") == "any" else "marker"
    color = tag_color(request.GET.get("color"))
    pattern = _match_pattern(name, mode)

    context = {
        "active_tab": "attach",
        "name": name,
        "mode": mode,
        "color": color,
        "palette": _palette_options(),
        "matched_total": 0,
        "samples": [],
        "existing": None,
        "conflict": "",
    }

    error_messages = {
        "name": "请先输入标签名称，再搜索旧稿挂接。",
        "none": "没有匹配的稿件。",
        "kind": "同名标签已存在且不是专栏标签，请更换名称。",
        "fail": "标签创建失败，请重试。",
    }
    context["msg"] = error_messages.get((request.GET.get("err") or "").strip(), "")

    applied = (request.GET.get("applied") or "") == "1"
    if applied:
        context["ok_msg"] = (
            f"已挂接 {to_int(request.GET.get('attached'), 0)} 篇"
            f"（此前已挂接 {to_int(request.GET.get('already'), 0)} 篇保持不变）。"
        )

    if not name:
        return render(request, "tags/attach.html", context)

    queryset, pattern = _attach_queryset(name, mode)
    existing = Tag.objects.filter(name=name).first()
    context["existing"] = existing
    if existing is not None and to_int(existing.kind, 3) != 3:
        context["conflict"] = "同名标签已存在且不是专栏标签，请更换名称后再挂接。"
        return render(request, "tags/attach.html", context)

    total = queryset.count()
    samples = list(
        queryset.order_by("-id").values("id", "DocTitle", "DocTitlePlain")[:30]
    )
    context["matched_total"] = total
    context["samples"] = [
        {
            "id": row["id"],
            "title": row["DocTitle"] or "",
            "hit": "标题" if pattern in (row["DocTitlePlain"] or "") else "正文",
        }
        for row in samples
    ]
    return render(request, "tags/attach.html", context)

@role_required()
def tag_attach_apply(request):
    """确认挂接：创建或复用同名专栏标签，按匹配结果幂等批量挂接。"""
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.attach")
    if denied:
        return denied

    name = _normalize_col(request.POST.get("name"))
    mode = "any" if (request.POST.get("mode") or "") == "any" else "marker"
    color = tag_color(request.POST.get("color"))
    if not name:
        return _redirect("/tags/attach/", err="name")

    queryset, _pattern = _attach_queryset(name, mode)
    doc_ids = list(queryset.values_list("id", flat=True))
    if not doc_ids:
        return _redirect("/tags/attach/", name=name, mode=mode, err="none")

    tag = Tag.objects.filter(name=name).first()
    if tag is not None and to_int(tag.kind, 3) != 3:
        return _redirect("/tags/attach/", name=name, mode=mode, err="kind")

    created = False
    if tag is None:
        try:
            tag = Tag.objects.create(name=name, color=color, kind=3)
            created = True
        except IntegrityError:
            tag = Tag.objects.filter(name=name).first()
    if tag is None:
        return _redirect("/tags/attach/", name=name, mode=mode, err="fail")

    already = set(
        DocTag.objects.filter(tag_id=tag.id, doc_id__in=doc_ids).values_list(
            "doc_id", flat=True
        )
    )
    new_ids = [doc_id for doc_id in doc_ids if doc_id not in already]
    if new_ids:
        with transaction.atomic():
            DocTag.objects.bulk_create(
                [DocTag(doc_id=doc_id, tag_id=tag.id) for doc_id in new_ids],
                ignore_conflicts=True,
            )
    return _redirect(
        "/tags/attach/",
        name=name,
        mode=mode,
        applied=1,
        attached=len(new_ids),
        already=len(already),
        tag=tag.id,
        created=1 if created else 0,
    )

@role_required()
def tag_add(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied

    name = (request.POST.get("name") or "").strip()
    color = tag_color(request.POST.get("color"))
    kind = 2 if (request.POST.get("kind") or "") == "2" else 3

    if not name:
        return _redirect(err="name")
    if len(name) > 50:
        return _redirect(err="long")
    if Tag.objects.filter(name=name).exists():
        return _redirect(err="dup")

    try:
        Tag.objects.create(name=name, color=color, kind=kind)
    except IntegrityError:
        return _redirect(err="dup")
    return _redirect(added=name)

@role_required()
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

    name = (request.POST.get("name") or "").strip()
    color = tag_color(request.POST.get("color"))
    kind = 2 if (request.POST.get("kind") or "") == "2" else 3

    if not name:
        return _redirect(err="name", kw=kw)
    if len(name) > 50:
        return _redirect(err="long", kw=kw)
    if Tag.objects.filter(name=name).exclude(pk=tag_id).exists():
        return _redirect(err="dup", kw=kw)

    try:
        Tag.objects.filter(pk=tag_id).update(name=name, color=color, kind=kind)
    except IntegrityError:
        return _redirect(err="dup", kw=kw)
    return _redirect(kw=kw)

@role_required()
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

    with transaction.atomic():
        DocTag.objects.filter(tag_id=tag_id).delete()
        tag.delete()
    return _redirect(kw=kw)

@role_required()
def tag_kindfix(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    Tag.objects.exclude(kind__in=(2, 3)).update(kind=3)
    return _redirect("/tags/maint/", fixed="kind")

@role_required()
def tag_typefix(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                "SELECT dt.doc_id, MIN(dt.tags_id) FROM doc_tags dt "
                "INNER JOIN tags t ON t.id = dt.tags_id AND t.kind = 2 "
                "GROUP BY dt.doc_id HAVING COUNT(*) > 1"
            )
            rows = cur.fetchall()
            for doc_id, keep_id in rows:
                cur.execute(
                    "DELETE FROM doc_tags WHERE doc_id=%s AND tags_id <> %s "
                    "AND tags_id IN (SELECT id FROM tags WHERE kind = 2)",
                    [int(doc_id), int(keep_id)],
                )
    return _redirect("/tags/maint/", fixed="type")

@role_required()
def tag_platform_add(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    try:
        platform_service.create_platform(_platform_payload(request.POST))
    except ValueError as exc:
        return _redirect("/tags/maint/", err=_platform_error_code(exc))
    return _redirect("/tags/maint/", fixed="p_added")


@role_required()
def tag_platform_save(request, code: str):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    try:
        platform_service.update_platform(code, _platform_payload(request.POST))
    except ValueError as exc:
        return _redirect("/tags/maint/", err=_platform_error_code(exc))
    return _redirect("/tags/maint/", fixed="p_saved")


@role_required()
def tag_platform_toggle(request, code: str):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    current = platform_service.platform_map().get(code)
    if current is None:
        return _redirect("/tags/maint/", err="p_missing")
    data = dict(current)
    data["enabled"] = not bool(current.get("enabled"))
    try:
        platform_service.update_platform(code, data)
    except ValueError as exc:
        return _redirect("/tags/maint/", err=_platform_error_code(exc))
    return _redirect("/tags/maint/", fixed="p_toggled")


@role_required()
def tag_platform_delete(request, code: str):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    try:
        platform_service.delete_platform(code)
    except ValueError as exc:
        return _redirect("/tags/maint/", err=_platform_error_code(exc))
    return _redirect("/tags/maint/", fixed="p_deleted")


@role_required()
def tag_platform_migrate(request, code: str):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    denied = require_perm(request, "tags.manage")
    if denied:
        return denied
    target = (request.POST.get("target") or "").strip()
    try:
        count = platform_service.migrate_platform(code, target)
    except ValueError as exc:
        return _redirect("/tags/maint/", err=_platform_error_code(exc))
    return _redirect("/tags/maint/", fixed="p_migrated", count=count)
