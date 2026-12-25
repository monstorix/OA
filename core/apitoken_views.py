"""API 管理页：列表 / 签发 / 编辑权限 / 轮换。

校验、data_scope 解析与写入全部走 `core.api.tokens`，与 CLI 共用同一套口径。
列表页只负责浏览与吊销；签发、编辑各自独立成页，避免同一屏出现多个表单。
令牌明文只在签发或轮换时显示一次。
"""

from __future__ import annotations

from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.api.http import fmt_datetime
from core.api.policy import all_data_scope, data_scope_summary, normalize_data_scope
from core.api.scopes import label_for, scope_options
from core.api.tokens import create, list_rows, revoke, rotate, update
from core.common import paginate
from core import platforms as platform_service
from core.decorators import require_perm
from core.forms import ApiTokenForm
from core.models import ApiToken, ApiTokenAudit, OAUser, Rundown, RundownCol, Tag

PAGE_SIZE = 20
FILTERS = (
    ("active", "有效"),
    ("revoked", "已吊销"),
    ("expired", "已过期"),
    ("all", "全部"),
)
MESSAGES = {
    "revoked": "令牌已吊销，调用方下一次请求将收到 401。",
    "updated": "令牌权限已更新，下一次请求立即生效。",
    "rotated": "令牌已轮换，旧明文立即失效；请保存新明文。",
    "pat_managed": "个人访问令牌由本人在「我的资料 → 个人访问令牌」管理，管理员只能吊销。",
}


def _form_defaults() -> dict:
    return {
        "name": "",
        "scopes": ["docs.read"],
        "expires": "",
        # 新签发的页面令牌默认不自动放全站；管理员显式选“全站”才放开。
        "docs_mode": "restricted",
        "reporter_ids": [],
        "tag_ids": [],
        "types": [],
        "statuses": [],
        "pool": [],
        "rundown_mode": "restricted",
        "colnames": [],
        "rundown_ids": "",
    }


def _int_list(values) -> list[int]:
    result = []
    for value in values or []:
        try:
            item = int(value)
        except (TypeError, ValueError):
            continue
        if item > 0 and item not in result:
            result.append(item)
    return result


def _summary(raw) -> str:
    try:
        return data_scope_summary(raw)
    except ValueError:
        return "全部（旧格式）"


def _form_scope(form: dict) -> dict:
    docs = {"mode": form["docs_mode"]}
    if form["docs_mode"] == "restricted":
        docs.update({
            "reporter_ids": form["reporter_ids"],
            "tag_ids": form["tag_ids"],
            "types": form["types"],
            "statuses": form["statuses"],
            "pool": form["pool"],
        })
    rundowns = {"mode": form["rundown_mode"]}
    if form["rundown_mode"] == "restricted":
        rundowns.update({
            "colnames": form["colnames"],
            "ids": _int_list(
                (form.get("rundown_ids") or "").replace("，", ",").split(",")),
        })
    return normalize_data_scope({"docs": docs, "rundowns": rundowns})


def _form_from_row(row: ApiToken) -> dict:
    try:
        data = normalize_data_scope(row.data_scope)
    except ValueError:
        data = all_data_scope()
    docs = data["docs"]
    rundowns = data["rundowns"]
    return {
        "id": row.id,
        "name": row.name,
        "scopes": (row.scopes or "").split(",") if row.scopes else [],
        "expires": row.expires_at.strftime("%Y-%m-%d") if row.expires_at else "",
        "docs_mode": docs.get("mode", "all"),
        "reporter_ids": docs.get("reporter_ids", []),
        "tag_ids": docs.get("tag_ids", []),
        "types": docs.get("types", []),
        "statuses": docs.get("statuses", []),
        "pool": docs.get("pool", []),
        "rundown_mode": rundowns.get("mode", "all"),
        "colnames": rundowns.get("colnames", []),
        "rundown_ids": ",".join(str(item) for item in rundowns.get("ids", [])),
    }


def _status(row: dict) -> tuple[str, str]:
    if row["revoked"]:
        return "已吊销", "theme-danger"
    if row["expired"]:
        return "已过期", "theme-warning"
    return "有效", "theme-success"


def _rows(records) -> list[dict]:
    rows = []
    for row in list_rows(records):
        status, status_class = _status(row)
        rows.append({
            "id": row["id"],
            "name": row["name"],
            "kind": row["kind"],
            "kind_label": row["kind_label"],
            "username": row["username"],
            "scopes": row["scopes"],
            "scope_items": [
                {"key": key, "label": label_for(key)} for key in row["scopes"]
            ],
            "data_scope_summary": row["data_scope_summary"],
            "created_text": fmt_datetime(row["created_at"]) or "-",
            "updated_text": fmt_datetime(row["updated_at"]) or "-",
            "last_used_text": fmt_datetime(row["last_used_at"]) or "从未使用",
            "expires_text": fmt_datetime(row["expires_at"]) or "不过期",
            "revoked": row["revoked"],
            "expired": row["expired"],
            "status": status,
            "status_class": status_class,
        })
    return rows


def _show_param(request) -> str:
    show = (request.GET.get("show") or "active").strip().lower()
    return show if show in {key for key, _label in FILTERS} else "active"


def _form_context(form: dict) -> dict:
    """新建/编辑页共用；选项最多取 500 条，避免一次页面拉全表。"""
    opts = scope_options(form["scopes"])
    return {
        "form": form,
        "scope_options": opts,
        "selected_scopes": [item for item in opts if item["checked"]],
        "reporter_options": list(OAUser.objects.order_by("id")[:500]),
        "tag_options": list(Tag.objects.order_by("kind", "id")[:500]),
        "platform_options": platform_service.choices(include_disabled=True),
        "column_options": list(RundownCol.objects.order_by("sortno", "id")[:500]),
        "rundown_options": list(
            Rundown.objects.order_by("-rdate", "-id")[:500]
        ),
        "selected_rundown_ids": _int_list(
            (form.get("rundown_ids") or "").replace("，", ",").split(",")
        ),
        "data_scope_summary": _summary(_form_scope(form)),
    }


def _created_payload(raw: str, token) -> dict:
    return {
        "raw": raw,
        "id": token.id,
        "name": token.name,
        "scopes": ", ".join((token.scopes or "").split(",")) or "-",
        "expires_at": fmt_datetime(token.expires_at) or "不过期",
    }


@login_required
def api_tokens(request):
    """令牌列表；签发/编辑在独立页面，列表只保留浏览与吊销。"""
    denied = require_perm(request, "api.manage", raise_exception=True)
    if denied:
        return denied

    message = MESSAGES.get((request.GET.get("msg") or "").strip(), "")
    danger = False
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "revoke":
            try:
                revoke(request.POST.get("target") or "",
                       getattr(request.user, "id", None),
                       getattr(request.user, "username", "") or "")
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                return redirect(reverse("api_tokens") + "?show=revoked&msg=revoked")

    show = _show_param(request)
    now = datetime.now()
    agg = ApiToken.objects.aggregate(
        active_count=Count(
            "id",
            filter=Q(revoked=False)
            & (Q(expires_at__isnull=True) | Q(expires_at__gt=now)),
        ),
        revoked_count=Count("id", filter=Q(revoked=True)),
        expired_count=Count(
            "id",
            filter=Q(revoked=False, expires_at__isnull=False, expires_at__lte=now),
        ),
        total_count=Count("id"),
    )
    counts = {
        "active": agg["active_count"],
        "revoked": agg["revoked_count"],
        "expired": agg["expired_count"],
        "all": agg["total_count"],
    }
    queryset = ApiToken.objects.all()
    if show == "revoked":
        queryset = queryset.filter(revoked=True)
    elif show == "expired":
        queryset = queryset.filter(
            revoked=False, expires_at__isnull=False, expires_at__lte=now)
    elif show == "active":
        queryset = queryset.filter(revoked=False).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=now))
    page_rows, page, total_pages, total = paginate(
        queryset.order_by("id"), request.GET.get("page"), PAGE_SIZE)
    rows = _rows(page_rows)
    filter_options = [
        {"key": key, "label": label, "count": counts[key]}
        for key, label in FILTERS
    ]
    show_label = dict(FILTERS).get(show, "有效")

    return render(request, "users/api_tokens.html", {
        "rows": rows,
        "counts": counts,
        "show": show,
        "show_label": show_label,
        "filter_options": filter_options,
        "page": page,
        "total_pages": total_pages,
        "total": total,
        "page_base": "?show=%s&page=" % show,
        "message": message,
        "danger": danger,
        "api_tab": "tokens",
    })


@login_required
def api_token_new(request):
    """签发页；成功后只在本页显示一次明文。"""
    denied = require_perm(request, "api.manage", raise_exception=True)
    if denied:
        return denied

    created = None
    message = ""
    danger = False
    form = _form_defaults()
    if request.method == "POST":
        token_form = ApiTokenForm(request.POST)
        form = token_form.page_data()
        if not token_form.is_valid():
            message, danger = token_form.first_error, True
        else:
            form = token_form.cleaned_data
            try:
                raw, token = create(
                    form["name"], form["scopes"], form["expires"],
                    form["data_scope"], getattr(request.user, "id", None),
                    getattr(request.user, "username", "") or "",
                )
                created = _created_payload(raw, token)
                form = _form_defaults()
            except ValueError as exc:
                message, danger = str(exc), True

    context = _form_context(form)
    context.update({
        "created": created,
        "message": message,
        "danger": danger,
        "api_tab": "tokens",
    })
    return render(request, "users/api_token_new.html", context)


@login_required
def api_token_edit(request, token_id: int):
    """编辑页；权限与可见范围修改、明文轮换都在这里完成。"""
    denied = require_perm(request, "api.manage", raise_exception=True)
    if denied:
        return denied

    row = get_object_or_404(ApiToken, pk=token_id)
    if row.revoked:
        return redirect(reverse("api_tokens") + "?show=revoked")
    if row.kind != ApiToken.KIND_SERVICE:
        return redirect(
            reverse("api_tokens") + "?show=all&msg=pat_managed"
        )

    show = _show_param(request)
    actor_id = getattr(request.user, "id", None)
    actor_name = getattr(request.user, "username", "") or ""
    form = _form_from_row(row)
    created = None
    message = MESSAGES.get((request.GET.get("msg") or "").strip(), "")
    danger = False

    if request.method == "POST":
        action = (request.POST.get("action") or "update").strip()
        if action == "rotate":
            try:
                raw, token = rotate(token_id, actor_id, actor_name)
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                row = token
                created = _created_payload(raw, token)
                message, danger = MESSAGES["rotated"], False
                form = _form_from_row(row)
        elif action == "revoke":
            try:
                revoke(str(token_id), actor_id, actor_name)
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                return redirect(reverse("api_tokens") + "?show=revoked&msg=revoked")
        else:
            token_form = ApiTokenForm(request.POST)
            if not token_form.is_valid():
                message, danger = token_form.first_error, True
                form = token_form.page_data()
            else:
                cleaned = token_form.cleaned_data
                try:
                    update(
                        token_id, cleaned["name"], cleaned["scopes"], cleaned["expires"],
                        cleaned["data_scope"], actor_id, actor_name,
                    )
                    return redirect(
                        reverse("api_token_edit", args=[token_id])
                        + "?show=%s&msg=updated" % show)
                except ValueError as exc:
                    message, danger = str(exc), True
                    form = token_form.page_data()

    audit_rows = list(ApiTokenAudit.objects.filter(token_id=token_id)[:10])
    action_labels = {
        "create": "签发",
        "update": "编辑",
        "rotate": "轮换明文",
        "revoke": "吊销",
    }
    for log in audit_rows:
        log.action_label = action_labels.get(log.action, log.action)
    context = _form_context(form)
    context.update({
        "token": row,
        "expired": bool(row.expires_at and row.expires_at <= datetime.now()),
        "created": created,
        "message": message,
        "danger": danger,
        "show": show,
        "audit": audit_rows,
        "api_tab": "tokens",
    })
    return render(request, "users/api_token_edit.html", context)
