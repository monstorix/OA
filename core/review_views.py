"""审核流程配置页：流程（平台绑定）与阶段（身份组绑定）维护。"""

from __future__ import annotations

import re
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse

from core import platforms as platform_service
from core import rbac, syslog
from core.common import to_int
from core.decorators import require_perm
from core.models import Doc, Platform, ReviewFlow, ReviewPreset, ReviewStage

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")

_FLASH_MESSAGES = {
    "created_flow": "审核流程已创建。",
    "saved_flow": "审核流程已保存。",
    "deleted_flow": "审核流程已删除。",
    "created_stage": "审核阶段已添加。",
    "saved_stage": "审核阶段已保存。",
    "deleted_stage": "审核阶段已删除。",
    "saved_presets": "常用审核意见已保存。",
}


def _flag(raw) -> bool:
    return str(raw or "").strip() in ("1", "on", "true", "True")


def _clean_key(raw) -> str:
    key = (raw or "").strip().lower()
    if not _KEY_RE.match(key):
        raise ValueError("阶段标识需为小写字母开头，由字母、数字、下划线组成（2–40 位）")
    return key


def _clean_name(raw, label: str) -> str:
    name = (raw or "").strip()[:40]
    if not name:
        raise ValueError("%s不能为空" % label)
    return name


def _clean_sortno(raw) -> int:
    value = to_int(raw, 0)
    if value <= 0 or value > 9999:
        raise ValueError("阶段序号需为 1–9999 的正整数")
    return value


def _selected_groups(request) -> list[str]:
    valid = {row["key"] for row in rbac.group_list(force=True)}
    result = []
    for raw in request.POST.getlist("groups"):
        name = (raw or "").strip()
        if name in valid and name not in result:
            result.append(name)
    return result


def _selected_platforms(request) -> list[str]:
    valid = {item["code"] for item in platform_service.all_platforms()}
    result = []
    for raw in request.POST.getlist("platforms"):
        code = (raw or "").strip()
        if code in valid and code not in result:
            result.append(code)
    return result


def _apply_groups(stage: ReviewStage, names: list[str]) -> None:
    stage.groups.set(Group.objects.filter(name__in=names))


def _bind_platforms(flow: ReviewFlow, codes: list[str]) -> None:
    Platform.objects.filter(review_flow=flow).exclude(code__in=codes).update(
        review_flow=None
    )
    if codes:
        Platform.objects.filter(code__in=codes).update(review_flow=flow)


def _handle_post(request) -> tuple[str, bool]:
    """处理配置动作；返回 (提示文案, 是否错误)。"""
    action = (request.POST.get("action") or "").strip()
    try:
        if action == "create_flow":
            name = _clean_name(request.POST.get("name"), "流程名称")
            if ReviewFlow.objects.filter(name=name).exists():
                raise ValueError("同名审核流程已存在")
            is_default = _flag(request.POST.get("is_default"))
            enabled = _flag(request.POST.get("enabled"))
            if is_default and not enabled:
                raise ValueError("默认流程需保持启用")
            platforms = _selected_platforms(request)
            with transaction.atomic():
                if is_default:
                    ReviewFlow.objects.filter(is_default=True).update(is_default=False)
                flow = ReviewFlow.objects.create(
                    name=name, is_default=is_default, enabled=enabled
                )
                _bind_platforms(flow, platforms)
                syslog.log_event(
                    actor=request.user, category="review",
                    action="review.flow.create",
                    summary="新建审核流程「%s」" % name,
                    target_type="review_flow", target_id=flow.id,
                    target_label=name,
                    detail={
                        "is_default": is_default,
                        "enabled": enabled,
                        "platforms": platforms,
                    },
                )
            return _FLASH_MESSAGES["created_flow"], False

        if action == "update_flow":
            flow = ReviewFlow.objects.filter(pk=to_int(request.POST.get("flow_id"), 0)).first()
            if flow is None:
                raise ValueError("审核流程不存在")
            name = _clean_name(request.POST.get("name"), "流程名称")
            if ReviewFlow.objects.filter(name=name).exclude(pk=flow.pk).exists():
                raise ValueError("同名审核流程已存在")
            is_default = _flag(request.POST.get("is_default"))
            enabled = _flag(request.POST.get("enabled"))
            if flow.is_default and not is_default:
                raise ValueError("至少保留一个默认流程")
            if flow.is_default and not enabled:
                raise ValueError("默认流程不能停用")
            if is_default and not enabled:
                raise ValueError("默认流程需保持启用")
            before_name = flow.name
            before_platforms = sorted(
                flow.platforms.values_list("code", flat=True)
            )
            platforms = _selected_platforms(request)
            changes = []
            if before_name != name:
                changes.append("名称「%s」→「%s」" % (before_name, name))
            if flow.is_default != is_default:
                changes.append("设为默认流程" if is_default else "取消默认流程")
            if flow.enabled != enabled:
                changes.append("启用" if enabled else "停用")
            if before_platforms != sorted(platforms):
                changes.append("绑定平台：%s → %s" % (
                    "、".join(before_platforms) or "无",
                    "、".join(sorted(platforms)) or "无",
                ))
            with transaction.atomic():
                if is_default and not flow.is_default:
                    ReviewFlow.objects.filter(is_default=True).exclude(pk=flow.pk).update(
                        is_default=False
                    )
                ReviewFlow.objects.filter(pk=flow.pk).update(
                    name=name, is_default=is_default, enabled=enabled
                )
                _bind_platforms(flow, platforms)
                if changes:
                    syslog.log_event(
                        actor=request.user, category="review",
                        action="review.flow.update",
                        summary="保存审核流程「%s」：%s" % (name, "、".join(changes)),
                        target_type="review_flow", target_id=flow.id,
                        target_label=name,
                        detail={
                            "name_before": before_name,
                            "name_after": name,
                            "is_default": is_default,
                            "enabled": enabled,
                            "platforms": platforms,
                        },
                    )
            return _FLASH_MESSAGES["saved_flow"], False

        if action == "delete_flow":
            flow = ReviewFlow.objects.filter(pk=to_int(request.POST.get("flow_id"), 0)).first()
            if flow is None:
                raise ValueError("审核流程不存在")
            if flow.is_default:
                raise ValueError("默认流程不能删除")
            if Platform.objects.filter(review_flow=flow).exists():
                raise ValueError("该流程仍绑定在平台上")
            if Doc.objects.filter(review_flow=flow).exists():
                raise ValueError("该流程仍有稿件在使用，不能删除")
            if ReviewFlow.objects.count() <= 1:
                raise ValueError("至少保留一个审核流程")
            flow_id, flow_name = flow.id, flow.name
            with transaction.atomic():
                flow.delete()
                syslog.log_event(
                    actor=request.user, category="review",
                    action="review.flow.delete",
                    summary="删除审核流程「%s」" % flow_name,
                    target_type="review_flow", target_id=flow_id,
                    target_label=flow_name,
                )
            return _FLASH_MESSAGES["deleted_flow"], False

        if action == "create_stage":
            flow = ReviewFlow.objects.filter(pk=to_int(request.POST.get("flow_id"), 0)).first()
            if flow is None:
                raise ValueError("审核流程不存在")
            key = _clean_key(request.POST.get("key"))
            name = _clean_name(request.POST.get("name"), "阶段名称")
            sortno = _clean_sortno(request.POST.get("sortno"))
            enabled = _flag(request.POST.get("enabled"))
            if ReviewStage.objects.filter(flow=flow, key=key).exists():
                raise ValueError("该流程中已存在相同阶段标识")
            if ReviewStage.objects.filter(flow=flow, sortno=sortno).exists():
                raise ValueError("该流程中已存在相同阶段序号")
            groups = _selected_groups(request)
            with transaction.atomic():
                stage = ReviewStage.objects.create(
                    flow=flow, key=key, name=name, sortno=sortno, enabled=enabled
                )
                _apply_groups(stage, groups)
                syslog.log_event(
                    actor=request.user, category="review",
                    action="review.stage.create",
                    summary="新增阶段「%s」（流程「%s」）" % (name, flow.name),
                    target_type="review_stage", target_id=stage.id,
                    target_label=name,
                    detail={
                        "flow": flow.name,
                        "key": key,
                        "sortno": sortno,
                        "enabled": enabled,
                        "groups": groups,
                    },
                )
            return _FLASH_MESSAGES["created_stage"], False

        if action == "update_stage":
            stage = ReviewStage.objects.select_related("flow").filter(
                pk=to_int(request.POST.get("stage_id"), 0)
            ).first()
            if stage is None:
                raise ValueError("审核阶段不存在")
            key = _clean_key(request.POST.get("key"))
            name = _clean_name(request.POST.get("name"), "阶段名称")
            sortno = _clean_sortno(request.POST.get("sortno"))
            enabled = _flag(request.POST.get("enabled"))
            if ReviewStage.objects.filter(flow=stage.flow, key=key).exclude(pk=stage.pk).exists():
                raise ValueError("该流程中已存在相同阶段标识")
            if ReviewStage.objects.filter(flow=stage.flow, sortno=sortno).exclude(pk=stage.pk).exists():
                raise ValueError("该流程中已存在相同阶段序号")
            groups = _selected_groups(request)
            before_groups = sorted(stage.groups.values_list("name", flat=True))
            changes = []
            if stage.key != key:
                changes.append("标识「%s」→「%s」" % (stage.key, key))
            if stage.name != name:
                changes.append("名称「%s」→「%s」" % (stage.name, name))
            if stage.sortno != sortno:
                changes.append("序号 %d → %d" % (stage.sortno, sortno))
            if stage.enabled != enabled:
                changes.append("启用" if enabled else "停用")
            if before_groups != sorted(groups):
                changes.append("身份组：%s → %s" % (
                    "、".join(rbac.group_label(g) for g in before_groups) or "不限",
                    "、".join(rbac.group_label(g) for g in sorted(groups)) or "不限",
                ))
            with transaction.atomic():
                ReviewStage.objects.filter(pk=stage.pk).update(
                    key=key, name=name, sortno=sortno, enabled=enabled
                )
                _apply_groups(stage, groups)
                if changes:
                    syslog.log_event(
                        actor=request.user, category="review",
                        action="review.stage.update",
                        summary="保存阶段「%s」（流程「%s」）：%s" % (
                            name, stage.flow.name, "、".join(changes)
                        ),
                        target_type="review_stage", target_id=stage.id,
                        target_label=name,
                        detail={
                            "flow": stage.flow.name,
                            "key": key,
                            "sortno": sortno,
                            "enabled": enabled,
                            "groups": groups,
                        },
                    )
            return _FLASH_MESSAGES["saved_stage"], False

        if action == "save_presets":
            items = request.POST.getlist("preset_item")
            raw_lines = items if items else (request.POST.get("presets") or "").splitlines()
            texts: list[str] = []
            seen: set[str] = set()
            for line in raw_lines:
                text = line.strip()
                if not text:
                    continue
                if len(text) > 60:
                    raise ValueError("单条常用意见不能超过 60 字")
                if text in seen:
                    continue
                seen.add(text)
                texts.append(text)
                if len(texts) > 12:
                    raise ValueError("常用意见最多设置 12 条")
            before_texts = list(
                ReviewPreset.objects.order_by("sortno", "id")
                .values_list("text", flat=True)
            )
            with transaction.atomic():
                ReviewPreset.objects.all().delete()
                ReviewPreset.objects.bulk_create([
                    ReviewPreset(text=text, sortno=index * 10)
                    for index, text in enumerate(texts)
                ])
                if texts != before_texts:
                    syslog.log_event(
                        actor=request.user, category="review",
                        action="review.presets.save",
                        summary="更新常用审核意见：共 %d 条" % len(texts),
                        target_type="review_presets", target_label="常用审核意见",
                        detail={
                            "count": len(texts),
                            "count_before": len(before_texts),
                        },
                    )
            return _FLASH_MESSAGES["saved_presets"], False

        if action == "delete_stage":
            stage = ReviewStage.objects.select_related("flow").filter(
                pk=to_int(request.POST.get("stage_id"), 0)
            ).first()
            if stage is None:
                raise ValueError("审核阶段不存在")
            flow = stage.flow
            if flow.stages.count() <= 1:
                raise ValueError("每个流程至少保留一个阶段")
            if Doc.objects.filter(
                review_flow=flow, status=0, review_stage=stage.sortno
            ).exists():
                raise ValueError("仍有在途稿件处于该阶段")
            stage_id, stage_name = stage.id, stage.name
            flow_name = flow.name
            with transaction.atomic():
                stage.delete()
                syslog.log_event(
                    actor=request.user, category="review",
                    action="review.stage.delete",
                    summary="删除阶段「%s」（流程「%s」）" % (stage_name, flow_name),
                    target_type="review_stage", target_id=stage_id,
                    target_label=stage_name,
                    detail={"flow": flow_name},
                )
            return _FLASH_MESSAGES["deleted_stage"], False
    except ValueError as exc:
        return str(exc), True
    return "", False


def _flow_rows() -> list[dict]:
    rows = []
    for flow in (
        ReviewFlow.objects.prefetch_related("stages__groups", "platforms")
        .order_by("-is_default", "id")
    ):
        stages = []
        for stage in flow.stages.all():
            groups = sorted(stage.groups.all(), key=lambda item: item.name)
            stages.append({
                "id": stage.id,
                "key": stage.key,
                "name": stage.name,
                "sortno": stage.sortno,
                "enabled": stage.enabled,
                "group_names": [g.name for g in groups],
                "group_rows": [
                    {"name": g.name, "label": rbac.group_label(g.name)} for g in groups
                ],
            })
        stages.sort(key=lambda item: (item["sortno"], item["id"]))
        platform_rows = sorted(flow.platforms.all(), key=lambda item: (item.sortno, item.code))
        rows.append({
            "id": flow.id,
            "name": flow.name,
            "is_default": flow.is_default,
            "enabled": flow.enabled,
            "stages": stages,
            "platform_rows": platform_rows,
            "platform_codes": [p.code for p in platform_rows],
            "next_sortno": (stages[-1]["sortno"] + 1) if stages else 1,
        })
    return rows


@login_required
def review_flows(request):
    denied = require_perm(request, "review.manage", raise_exception=True)
    if denied:
        return denied

    message = ""
    danger = False
    if request.method == "POST":
        message, danger = _handle_post(request)
        if not danger:
            return redirect(
                reverse("review_flows") + "?" + urlencode({"msg": message})
            )

    flash = _FLASH_MESSAGES.get((request.GET.get("msg") or "").strip(), "")
    presets = list(
        ReviewPreset.objects.order_by("sortno", "id").values_list("text", flat=True)
    )
    return render(
        request,
        "users/review_flows.html",
        {
            "flows": _flow_rows(),
            "groups": rbac.group_list(force=True),
            "platforms": platform_service.choices(include_disabled=True),
            "reject_presets": presets,
            "reject_presets_count": len(presets),
            "reject_presets_text": "\n".join(presets),
            "message": message or flash,
            "danger": danger,
        },
    )
