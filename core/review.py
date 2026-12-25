"""稿件审核流程服务（唯一判定入口）。

设计要点：
- 流程 = 若干有序阶段（ReviewStage），稿件在途时固定 ``Doc.review_flow``；
  未固定时按「平台绑定流程 → 默认流程 → 首个可用流程 → 合成单审兜底」解析，
  因此单审场景永远有默认路径可用；
- 聚合状态仍只用 ``Doc.status`` 的 0/1/2：中间阶段通过后保持 0 并推进
  ``review_stage``，终审通过置 1，任一阶段不通过置 2；
- 终审通过后正文再修改保持 status=1（宽松流程），但通过版号与当前版号不一致
  会标记为 stale，由页面显著提醒其他编辑/读者，复审通过后清除提醒；
- 可审人 = 具备 ``docs.review`` 且（阶段未绑定身份组，或用户身份组在绑定列表内）；
  判定集中在 ``can_act``，便于以后扩展更细的规则；
- 审核流水写入 DocReview，阶段/审核人以快照保存，审核意见对作者与读者公开。
"""

from __future__ import annotations

import contextvars

from dataclasses import dataclass
from datetime import datetime

from django.db import DatabaseError, transaction
from django.db.models import F

from core import rbac, scope as doc_scope
from core.models import (
    Doc, DocReview, DocReviewEdit, Platform, ReviewFlow, ReviewStage,
)

DECISION_APPROVE = "approve"
DECISION_REJECT = "reject"
DECISION_RESUBMIT = "resubmit"
DECISION_CORRECT = "correct"

DECISION_LABELS = {
    DECISION_APPROVE: "通过",
    DECISION_REJECT: "未通过",
    DECISION_RESUBMIT: "重新提交",
    DECISION_CORRECT: "状态更正",
}

DECISION_TONES = {
    DECISION_APPROVE: "success",
    DECISION_REJECT: "danger",
    DECISION_RESUBMIT: "info",
    DECISION_CORRECT: "warning",
}

ERROR_MESSAGES = {
    "comment": "请填写不通过意见。",
    "correct_comment": "请填写更正原因。",
    "same_status": "当前已是该状态。",
    "target": "更正目标状态不合法。",
    "stage_perm": "当前阶段仅限指定身份组审核。",
    "closed": "稿件已通过审核且正文未变动。",
    "rejected": "稿件未通过，需重新提交审核。",
    "no_perm": "无权限执行该操作。",
    "not_found": "稿件不存在。",
    "decision": "审核动作不合法。",
    "state": "当前稿件状态无法执行该操作。",
    "not_rejected": "只有未通过的稿件可以重新提交审核。",
    "comment_new": "请填写订正后的审核意见。",
    "comment_same": "审核意见没有变化。",
    "comment_too_long": "审核意见不能超过 2000 字。",
    "review_not_found": "审核记录不存在。",
    "rollback_target": "回滚目标版本不存在或缺少正文快照。",
    "rollback_same": "当前正文已与该版本一致。",
    "rollback_perm": "无权限回滚该稿件版本。",
}

SUCCESS_MESSAGES = {
    DECISION_APPROVE: "审核通过已记录。",
    DECISION_REJECT: "未通过审核已记录。",
    DECISION_RESUBMIT: "已重新提交审核。",
    DECISION_CORRECT: "审核状态已更正。",
    "comment_fixed": "审核意见已订正。",
    "rollback": "稿件正文已回滚并生成新版本。",
}

# 不通过时的常用意见默认值（由 0030 迁移写入 review_presets，管理员可在
# 「审核流程」设置页调整；表不可用时回退到这里，避免阻断页面渲染）。
DEFAULT_REJECT_PRESET_COMMENTS = (
    "请补充信息来源并核实",
    "标题需精简或修改",
    "正文表述需调整",
    "缺少必要要素，请补充",
    "图片或视频素材需补充",
    "请与值班编辑确认审核处理方式",
)


def reject_presets() -> list[str]:
    """当前生效的不通过常用意见（管理员配置为空则返回空列表）。"""
    try:
        from core.models import ReviewPreset

        return list(
            ReviewPreset.objects.order_by("sortno", "id").values_list("text", flat=True)
        )
    except DatabaseError:
        return list(DEFAULT_REJECT_PRESET_COMMENTS)


class ReviewError(Exception):
    """审核动作被拒绝：``code`` 用于页面提示协议，``message`` 为可读文案。"""

    def __init__(self, code: str, message: str = ""):
        self.code = code
        self.message = message or ERROR_MESSAGES.get(code, "操作失败。")
        super().__init__(self.message)


@dataclass(frozen=True)
class StageSpec:
    id: int | None
    flow_id: int | None
    key: str
    name: str
    sortno: int
    groups: frozenset[str] = frozenset()


@dataclass(frozen=True)
class FlowSpec:
    id: int | None
    name: str
    is_default: bool
    enabled: bool
    stages: tuple[StageSpec, ...]

    @property
    def first_stage(self) -> StageSpec | None:
        return self.stages[0] if self.stages else None

    @property
    def last_stage(self) -> StageSpec | None:
        return self.stages[-1] if self.stages else None

    def stage_by_order(self, order) -> StageSpec | None:
        try:
            number = int(order or 0)
        except (TypeError, ValueError):
            number = 0
        for stage in self.stages:
            if int(stage.sortno) == number:
                return stage
        return None

    def stage_index(self, stage: StageSpec | None) -> int:
        if stage is None:
            return -1
        for index, item in enumerate(self.stages):
            if item.sortno == stage.sortno:
                return index
        return -1


FALLBACK_STAGE_KEY = "editor_review"
FALLBACK_STAGE_NAME = "编辑审核"


def synthetic_flow() -> FlowSpec:
    """无任何可用流程配置时的单审兜底。"""
    return FlowSpec(
        id=None,
        name="默认审核流程",
        is_default=True,
        enabled=True,
        stages=(
            StageSpec(
                id=None,
                flow_id=None,
                key=FALLBACK_STAGE_KEY,
                name=FALLBACK_STAGE_NAME,
                sortno=1,
                groups=frozenset(),
            ),
        ),
    )


class ReviewSnapshot:
    """一次请求内复用的审核流程快照，避免列表逐行查库。"""

    def __init__(
        self,
        flows: dict[int, FlowSpec] | None = None,
        default_flow_id: int | None = None,
        platform_flows: dict[str, int] | None = None,
    ):
        self.flows = dict(flows or {})
        self.default_flow_id = default_flow_id
        self.platform_flows = dict(platform_flows or {})
        self._fallback = synthetic_flow()

    def _flow_usable(self, flow: FlowSpec | None, *, require_enabled: bool = True) -> bool:
        if flow is None:
            return False
        if require_enabled and not flow.enabled:
            return False
        return bool(flow.stages)

    def _default_flow(self) -> FlowSpec | None:
        flow = self.flows.get(self.default_flow_id or 0)
        if self._flow_usable(flow):
            return flow
        for candidate in self.flows.values():
            if candidate.is_default and self._flow_usable(candidate):
                return candidate
        for flow in sorted(self.flows.values(), key=lambda item: (item.id or 0)):
            if self._flow_usable(flow):
                return flow
        return None

    def flow_for_platform(self, platform_code) -> FlowSpec:
        """按平台当前配置解析流程（不参考稿件上已固定的流程）。"""
        code = str(platform_code or "").strip()
        flow_id = self.platform_flows.get(code)
        flow = self.flows.get(flow_id or 0)
        if self._flow_usable(flow):
            return flow
        default = self._default_flow()
        return default or self._fallback

    def flow_for_doc(self, doc) -> FlowSpec:
        """稿件流程：在途已固定则固定；否则按平台 → 默认 → 首个可用解析。"""
        pinned_id = getattr(doc, "review_flow_id", None)
        pinned = self.flows.get(pinned_id or 0)
        # 在途固定的流程即使后续停用/调整，仍按当时流程走到结束，避免中途换轨；
        # 但若该流程已无任何启用阶段，则退回常规解析。
        if pinned is not None and pinned.stages:
            return pinned
        return self.flow_for_platform(getattr(doc, "platform_id", ""))

    def flow_by_id(self, flow_id) -> FlowSpec | None:
        return self.flows.get(int(flow_id or 0))


_REQUEST_SNAPSHOT: contextvars.ContextVar[ReviewSnapshot | None] = contextvars.ContextVar(
    "oa_review_snapshot", default=None
)
_IN_REQUEST: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "oa_review_in_request", default=False
)


def begin_request() -> None:
    """开始一个请求的审核快照记忆（由中间件成对调用）。"""
    _REQUEST_SNAPSHOT.set(None)
    _IN_REQUEST.set(True)


def end_request() -> None:
    """结束请求并丢弃快照，避免跨请求陈旧。"""
    _REQUEST_SNAPSHOT.set(None)
    _IN_REQUEST.set(False)


def load_snapshot() -> ReviewSnapshot:
    """从库里加载启用阶段的流程、默认流程与平台绑定快照（请求内复用）。"""
    if _IN_REQUEST.get():
        cached = _REQUEST_SNAPSHOT.get()
        if cached is not None:
            return cached
    try:
        flow_rows = list(ReviewFlow.objects.order_by("id").values(
            "id", "name", "is_default", "enabled"
        ))
        stage_rows = list(
            ReviewStage.objects.filter(enabled=True)
            .order_by("flow_id", "sortno", "id")
            .values("id", "flow_id", "key", "name", "sortno")
        )
        through = ReviewStage.groups.through
        group_links = list(
            through.objects.filter(reviewstage__enabled=True)
            .values_list("reviewstage_id", "group__name")
        )
        platform_flows = {
            str(row["code"]): int(row["review_flow_id"])
            for row in Platform.objects.exclude(review_flow__isnull=True)
            .values("code", "review_flow_id")
        }
    except DatabaseError:
        return ReviewSnapshot()

    groups_by_stage: dict[int, set[str]] = {}
    for stage_id, name in group_links:
        if name:
            groups_by_stage.setdefault(int(stage_id), set()).add(name)

    by_flow: dict[int, list[StageSpec]] = {}
    for row in stage_rows:
        spec = StageSpec(
            id=int(row["id"]),
            flow_id=int(row["flow_id"]),
            key=str(row["key"] or ""),
            name=str(row["name"] or ""),
            sortno=int(row["sortno"] or 1),
            groups=frozenset(groups_by_stage.get(int(row["id"]), set())),
        )
        by_flow.setdefault(spec.flow_id, []).append(spec)

    flows: dict[int, FlowSpec] = {}
    default_flow_id = None
    for row in flow_rows:
        flow_id = int(row["id"])
        stages = tuple(sorted(
            by_flow.get(flow_id, []), key=lambda item: (item.sortno, item.id or 0)
        ))
        flow = FlowSpec(
            id=flow_id,
            name=str(row["name"] or ""),
            is_default=bool(row["is_default"]),
            enabled=bool(row["enabled"]),
            stages=stages,
        )
        flows[flow_id] = flow
        if flow.is_default and default_flow_id is None:
            default_flow_id = flow_id
    snapshot = ReviewSnapshot(flows, default_flow_id, platform_flows)
    if _IN_REQUEST.get():
        _REQUEST_SNAPSHOT.set(snapshot)
    return snapshot


def _status_code(value) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        number = 0
    return number if number in (0, 1, 2) else 0


def basic_state(doc, snapshot: ReviewSnapshot | None = None) -> dict:
    """推导稿件的审核展示状态（不写库）。"""
    snapshot = snapshot or load_snapshot()
    status = _status_code(getattr(doc, "status", 0))
    flow = snapshot.flow_for_doc(doc)
    approved_ver = int(getattr(doc, "review_approved_ver", 0) or 0)
    ver = int(getattr(doc, "ver", 1) or 1)
    round_no = int(getattr(doc, "review_round", 1) or 1)
    stale = status == 1 and approved_ver > 0 and ver > approved_ver
    multi = len(flow.stages) > 1

    stage = None
    stage_order = 0
    stage_name = ""
    if status == 0:
        raw_order = int(getattr(doc, "review_stage", 0) or 0)
        stage = flow.stage_by_order(raw_order) or flow.first_stage
        if stage is not None:
            stage_order = int(stage.sortno)
            stage_name = stage.name
            status_text = ("待" + stage.name) if multi else "未审"
        else:
            status_text = "未审"
    elif status == 1:
        status_text = "已通过"
    else:
        status_text = "未通过"

    stale_tip = ""
    if stale:
        stale_tip = "通过于 v%d，正文已修改至 v%d" % (approved_ver, ver)

    return {
        "status": status,
        "status_text": status_text,
        "flow": flow,
        "flow_id": flow.id,
        "flow_name": flow.name,
        "is_multi": multi,
        "stage": stage,
        "stage_order": stage_order,
        "stage_name": stage_name,
        "round": round_no,
        "ver": ver,
        "approved_ver": approved_ver,
        "stale": stale,
        "stale_tip": stale_tip,
        "status_tip": " / ".join(
            part for part in (
                flow.name if multi else "",
                stage_name,
                stale_tip,
            ) if part
        ),
    }


def stage_eligible(user, stage: StageSpec | None) -> bool:
    """身份组资格：阶段未绑定身份组则不限制，绑定后需属于其一。"""
    if stage is None:
        return False
    if not stage.groups:
        return True
    return bool(set(rbac.group_keys_for(user)) & set(stage.groups))


def can_act(user, doc, snapshot: ReviewSnapshot | None = None,
            state: dict | None = None) -> bool:
    """当前用户此刻能否对该稿件执行审核动作（通过/不通过/复审确认）。"""
    if not getattr(user, "is_authenticated", False):
        return False
    if not rbac.has_perm(user, "docs.review"):
        return False
    snapshot = snapshot or load_snapshot()
    state = state or basic_state(doc, snapshot)
    if state["status"] == 0:
        return stage_eligible(user, state["stage"])
    if state["status"] == 1 and state["stale"]:
        return stage_eligible(user, state["flow"].last_stage)
    return False


def can_resubmit(user, doc, state: dict | None = None) -> bool:
    """未通过后，作者/有编辑权者能否重新提交审核。"""
    if not getattr(user, "is_authenticated", False):
        return False
    state = state or basic_state(doc)
    if state["status"] != 2:
        return False
    return doc_scope.can_edit(user, doc)


def _denial_error(user, state: dict) -> ReviewError:
    if state["status"] == 1 and not state["stale"]:
        return ReviewError("closed")
    if state["status"] == 2:
        return ReviewError("rejected")
    if state["status"] == 0:
        return ReviewError("stage_perm")
    return ReviewError("state")


def apply_action(doc_id: int, user, decision: str, comment: str = "",
                 *, require_comment: bool = True) -> dict:
    """执行一次审核动作（通过/不通过/复审确认），写流水并推进状态。"""
    decision = (decision or "").strip()
    if decision not in (DECISION_APPROVE, DECISION_REJECT):
        raise ReviewError("decision")
    comment = (comment or "").strip()[:2000]
    if decision == DECISION_REJECT and require_comment and not comment:
        raise ReviewError("comment")

    with transaction.atomic():
        doc = (
            Doc.objects.select_for_update()
            .select_related("platform")
            .filter(pk=doc_id)
            .first()
        )
        if doc is None:
            raise ReviewError("not_found")
        snapshot = load_snapshot()
        state = basic_state(doc, snapshot)
        if not can_act(user, doc, snapshot, state):
            raise _denial_error(user, state)
        flow = state["flow"]
        stage = state["stage"] if state["status"] == 0 else flow.last_stage
        if stage is None:
            raise ReviewError("state")

        now = datetime.now()
        doc_ver = int(doc.ver or 1)
        updates = {
            "modifier_id": user.id,
            "modtime": now,
            "row_ver": F("row_ver") + 1,
        }
        if flow.id:
            updates["review_flow_id"] = doc.review_flow_id or flow.id

        if decision == DECISION_APPROVE:
            if state["status"] == 0:
                stages = flow.stages
                index = flow.stage_index(stage)
                if index < len(stages) - 1:
                    updates["review_stage"] = stages[index + 1].sortno
                    updates["status"] = 0
                else:
                    updates["status"] = 1
                    updates["review_stage"] = 0
                    updates["review_approved_ver"] = doc_ver
            else:
                # 审后改稿的复审确认：通过新版号，清除 stale 提醒。
                updates["status"] = 1
                updates["review_stage"] = 0
                updates["review_approved_ver"] = doc_ver
        else:
            updates["status"] = 2
            updates["review_stage"] = 0
            updates["review_approved_ver"] = 0

        Doc.objects.filter(pk=doc_id).update(**updates)
        review_row = DocReview.objects.create(
            doc_id=doc_id,
            round=state["round"],
            stage_order=stage.sortno,
            stage_key=stage.key,
            stage_name=stage.name,
            decision=decision,
            reviewer_id=user.id,
            reviewer_name=(getattr(user, "username", "") or "")[:20],
            comment=comment,
            doc_ver=doc_ver,
            created_at=now,
        )

    return {
        "review": review_row,
        "decision": decision,
        "flow": flow,
        "stage": stage,
        "status": updates.get("status", state["status"]),
        "stale_cleared": bool(state["stale"] and decision == DECISION_APPROVE),
    }


def resubmit(doc_id: int, user) -> dict:
    """未通过后重新提交：轮次 +1，按平台当前流程从第一阶段开始。"""
    with transaction.atomic():
        doc = (
            Doc.objects.select_for_update()
            .select_related("platform")
            .filter(pk=doc_id)
            .first()
        )
        if doc is None:
            raise ReviewError("not_found")
        state = basic_state(doc)
        if state["status"] != 2:
            raise ReviewError("not_rejected")
        if not doc_scope.can_edit(user, doc):
            raise ReviewError("no_perm")

        snapshot = load_snapshot()
        flow = snapshot.flow_for_platform(doc.platform_id)
        stage = flow.first_stage or synthetic_flow().first_stage
        old_round = int(doc.review_round or 1)
        new_round = old_round + 1
        now = datetime.now()
        updates = {
            "status": 0,
            "review_stage": stage.sortno,
            "review_round": new_round,
            "review_approved_ver": 0,
            "row_ver": F("row_ver") + 1,
            "modifier_id": user.id,
            "modtime": now,
        }
        if flow.id:
            updates["review_flow_id"] = flow.id
        Doc.objects.filter(pk=doc_id).update(**updates)
        review_row = DocReview.objects.create(
            doc_id=doc_id,
            round=new_round,
            stage_order=stage.sortno,
            stage_key=stage.key,
            stage_name=stage.name,
            decision=DECISION_RESUBMIT,
            reviewer_id=user.id,
            reviewer_name=(getattr(user, "username", "") or "")[:20],
            comment="",
            doc_ver=int(doc.ver or 1),
            created_at=now,
        )
    return {
        "review": review_row,
        "flow": flow,
        "stage": stage,
        "round": new_round,
    }


def can_correct(user) -> bool:
    """是否具备状态更正能力（容错入口，需审稿权限；更正会写入审核记录）。"""
    return bool(
        getattr(user, "is_authenticated", False)
        and rbac.has_perm(user, "docs.review")
    )


def correct_status(doc_id: int, user, target_status, comment: str = "") -> dict:
    """人工更正审核状态（容错）：回到待审 / 改为已通过 / 改为未通过。

    用于快速纠正误操作，同时保留完整审计：更正原因写入审核记录并对作者公开。
    状态实际变化时开启新一轮审核（round + 1），避免旧轮次的通过/驳回流影响
    新状态下的步骤展示；审后改稿的「已通过」确认则不换轮次。
    """
    if not can_correct(user):
        raise ReviewError("no_perm")
    try:
        target = int(str(target_status).strip())
    except (TypeError, ValueError):
        raise ReviewError("target")
    if target not in (0, 1, 2):
        raise ReviewError("target")
    reason = (comment or "").strip()[:2000]
    if not reason:
        raise ReviewError("correct_comment")

    with transaction.atomic():
        doc = (
            Doc.objects.select_for_update()
            .select_related("platform")
            .filter(pk=doc_id)
            .first()
        )
        if doc is None:
            raise ReviewError("not_found")
        snapshot = load_snapshot()
        state = basic_state(doc, snapshot)
        current = state["status"]
        flow = state["flow"]
        first_stage = flow.first_stage or synthetic_flow().first_stage

        same = current == target
        if same:
            reset_to_first = (
                target == 0
                and int(state["stage_order"] or 0) > int(first_stage.sortno)
            )
            if not ((target == 1 and state["stale"]) or reset_to_first):
                raise ReviewError("same_status")
            status_changed = False
        else:
            status_changed = True

        now = datetime.now()
        old_round = int(doc.review_round or 1)
        new_round = old_round + 1 if status_changed else old_round
        doc_ver = int(doc.ver or 1)
        updates = {
            "modifier_id": user.id,
            "modtime": now,
            "row_ver": F("row_ver") + 1,
        }
        if target == 0:
            updates.update({
                "status": 0,
                "review_stage": first_stage.sortno,
                "review_round": new_round,
                "review_approved_ver": 0,
            })
            if flow.id:
                updates["review_flow_id"] = doc.review_flow_id or flow.id
            record_stage_order = first_stage.sortno
        elif target == 1:
            updates.update({
                "status": 1,
                "review_stage": 0,
                "review_approved_ver": doc_ver,
            })
            if status_changed:
                updates["review_round"] = new_round
            if flow.id and not doc.review_flow_id:
                updates["review_flow_id"] = flow.id
            record_stage_order = 0
        else:
            updates.update({
                "status": 2,
                "review_stage": 0,
                "review_approved_ver": 0,
            })
            if status_changed:
                updates["review_round"] = new_round
            record_stage_order = 0

        Doc.objects.filter(pk=doc_id).update(**updates)
        target_label = {0: "待审", 1: "已通过", 2: "未通过"}[target]
        record_comment = "状态更正：%s → %s；原因：%s" % (
            state["status_text"], target_label, reason
        )
        review_row = DocReview.objects.create(
            doc_id=doc_id,
            round=new_round,
            stage_order=record_stage_order,
            stage_key="status_correction",
            stage_name="状态更正",
            decision=DECISION_CORRECT,
            reviewer_id=user.id,
            reviewer_name=(getattr(user, "username", "") or "")[:20],
            comment=record_comment,
            doc_ver=doc_ver,
            created_at=now,
        )

    return {
        "review": review_row,
        "status": target,
        "round": new_round,
        "stale_cleared": bool(current == 1 and state["stale"] and target == 1),
    }


def correct_review_comment(review_id: int, user, comment: str,
                           reason: str = "", *, doc_id: int | None = None) -> dict:
    """订正已写入的审核意见：就地更新当前意见，原/新文本写入订正留痕。

    不新增审核流水、不改状态与轮次，避免为改一个错字制造新的审核动作；
    每次订正都保留原文、订正后文本、操作人与时间，页面可回溯。
    """
    if not can_correct(user):
        raise ReviewError("no_perm")
    new_comment = (comment or "").strip()
    if not new_comment:
        raise ReviewError("comment_new")
    if len(new_comment) > 2000:
        raise ReviewError("comment_too_long")
    clean_reason = " ".join((reason or "").split())[:200]

    with transaction.atomic():
        queryset = DocReview.objects.select_for_update().select_related("doc")
        if doc_id is not None:
            queryset = queryset.filter(doc_id=doc_id)
        row = queryset.filter(pk=review_id).first()
        if row is None:
            raise ReviewError("review_not_found")
        doc = row.doc
        if doc is None or doc.deleted_at is not None:
            raise ReviewError("not_found")
        before = row.comment or ""
        if before.strip() == new_comment:
            raise ReviewError("comment_same")
        now = datetime.now()
        DocReviewEdit.objects.create(
            review_id=row.id,
            editor_id=user.id,
            editor_name=(getattr(user, "username", "") or "")[:20],
            before_comment=before,
            after_comment=new_comment,
            reason=clean_reason,
            created_at=now,
        )
        DocReview.objects.filter(pk=row.id).update(comment=new_comment)
        row.comment = new_comment
    return {"review": row, "reason": clean_reason}


def _edit_items(review_ids) -> dict[int, list[dict]]:
    ids = [int(value) for value in review_ids if value]
    if not ids:
        return {}
    grouped: dict[int, list[dict]] = {}
    rows = (
        DocReviewEdit.objects.filter(review_id__in=ids)
        .order_by("id")
        .values(
            "review_id", "editor_name", "before_comment", "after_comment",
            "reason", "created_at",
        )
    )
    for row in rows:
        grouped.setdefault(int(row["review_id"]), []).append({
            "editor_name": row["editor_name"] or "—",
            "before_comment": row["before_comment"] or "",
            "after_comment": row["after_comment"] or "",
            "reason": row["reason"] or "",
            "created_at": row["created_at"],
            "created_text": (
                row["created_at"].strftime("%Y/%m/%d %H:%M")
                if row["created_at"] else ""
            ),
        })
    return grouped


def _review_item(row: DocReview, edits: list[dict] | None = None) -> dict:
    tone = DECISION_TONES.get(row.decision, "secondary")
    edit_rows = list(edits or [])
    return {
        "id": row.id,
        "doc_id": row.doc_id,
        "round": int(row.round or 1),
        "stage_order": int(row.stage_order or 1),
        "stage_key": row.stage_key or "",
        "stage_name": row.stage_name or "",
        "decision": row.decision,
        "decision_label": DECISION_LABELS.get(row.decision, row.decision),
        "decision_tone": tone,
        "reviewer_name": row.reviewer_name or "—",
        "comment": row.comment or "",
        "edited": bool(edit_rows),
        "edits": edit_rows,
        "doc_ver": int(row.doc_ver or 0),
        "created_at": row.created_at,
        "created_text": (
            row.created_at.strftime("%Y/%m/%d %H:%M") if row.created_at else ""
        ),
    }


def history_for_doc(doc_id: int, limit: int = 100) -> list[dict]:
    """审核流水（新→旧），供页面时间线与最新意见展示。"""
    rows = list(DocReview.objects.filter(doc_id=doc_id).order_by("-id")[:limit])
    edits_map = _edit_items([row.id for row in rows])
    return [_review_item(row, edits_map.get(row.id, [])) for row in rows]


def latest_rejection(doc_id: int) -> dict | None:
    """当前最后一次驳回意见（记者可见）；无记录返回 None。"""
    row = (
        DocReview.objects.filter(doc_id=doc_id, decision=DECISION_REJECT)
        .order_by("-id")
        .first()
    )
    if not row:
        return None
    edits_map = _edit_items([row.id])
    return _review_item(row, edits_map.get(row.id, []))


def steps_for_doc(doc, snapshot: ReviewSnapshot | None = None,
                  state: dict | None = None) -> list[dict]:
    """流程步骤进度（多阶段时供步骤条展示）。"""
    snapshot = snapshot or load_snapshot()
    state = state or basic_state(doc, snapshot)
    flow = state["flow"]
    if len(flow.stages) <= 1:
        return []
    reviews = list(
        DocReview.objects.filter(doc_id=doc.id, round=state["round"]).order_by("id")
    )
    reject_orders = [
        int(row.stage_order) for row in reviews if row.decision == DECISION_REJECT
    ]
    rejected_stage = max(reject_orders) if reject_orders else 0
    steps = []
    for stage in flow.stages:
        approve_row = None
        reject_row = None
        for row in reviews:
            if int(row.stage_order) != int(stage.sortno):
                continue
            if row.decision == DECISION_APPROVE:
                approve_row = row
            elif row.decision == DECISION_REJECT:
                reject_row = row
        rec = None
        if approve_row is not None:
            step_state = "done"
            rec = approve_row
        elif reject_row is not None:
            step_state = "rejected"
            rec = reject_row
        elif state["status"] == 0:
            current_order = int(state["stage_order"] or (
                flow.first_stage.sortno if flow.first_stage else 1
            ))
            if int(stage.sortno) < current_order:
                step_state = "done"
            elif int(stage.sortno) == current_order:
                step_state = "current"
            else:
                step_state = "upcoming"
        elif state["status"] == 1:
            step_state = "done"
        elif state["status"] == 2:
            if rejected_stage and int(stage.sortno) < rejected_stage:
                step_state = "done"
            else:
                step_state = "upcoming"
        else:
            step_state = "upcoming"
        steps.append({
            "sortno": int(stage.sortno),
            "key": stage.key,
            "name": stage.name,
            "state": step_state,
            "reviewer_name": rec.reviewer_name if rec else "",
            "created_text": (
                rec.created_at.strftime("%Y/%m/%d %H:%M")
                if rec and rec.created_at else ""
            ),
            "comment": (rec.comment or "") if rec else "",
            "decision_label": DECISION_LABELS.get(rec.decision, "") if rec else "",
            "stale": bool(state["stale"] and stage is flow.last_stage),
        })
    return steps
