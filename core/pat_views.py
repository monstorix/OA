"""个人访问令牌（PAT）自助页：登录用户签发 / 轮换 / 吊销自己的令牌。

PAT 绑定当前账号：scope 上限由本人网页端权限决定，可见范围按身份组权限每请求实时
推导；默认带有效期，改密不吊销，账号停用/删除立即失效。服务令牌仍由管理员在
`/api-tokens/` 管理。
"""

from __future__ import annotations

from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse

from core.api.http import fmt_datetime
from core.api.scopes import allowed_scopes_for, label_for, scope_options
from core.api.tokens import (
    PAT_DAY_OPTIONS,
    PAT_DEFAULT_DAYS,
    PAT_MAX_DAYS,
    create_pat,
    list_rows,
    revoke,
    rotate,
)
from core.forms import PatTokenForm
from core.models import ApiToken

MESSAGES = {
    "revoked": "令牌已吊销，调用方下一次请求将收到 401。",
}


def _own_token(request, token_id):
    if not str(token_id or "").isdigit():
        return None
    return ApiToken.objects.filter(
        pk=int(token_id), kind=ApiToken.KIND_PAT, user_id=request.user.id
    ).first()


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
            "scopes": row["scopes"],
            "scope_items": [
                {"key": key, "label": label_for(key)} for key in row["scopes"]
            ],
            "data_scope_summary": row["data_scope_summary"],
            "created_text": fmt_datetime(row["created_at"]) or "-",
            "last_used_text": fmt_datetime(row["last_used_at"]) or "从未使用",
            "expires_text": fmt_datetime(row["expires_at"]) or "-",
            "revoked": row["revoked"],
            "expired": row["expired"],
            "status": status,
            "status_class": status_class,
        })
    return rows


def _created_payload(raw: str, token) -> dict:
    return {
        "raw": raw,
        "id": token.id,
        "name": token.name,
        "scopes": ", ".join((token.scopes or "").split(",")) or "-",
        "expires_at": fmt_datetime(token.expires_at) or "-",
    }


@login_required
def account_tokens(request):
    """我的资料 · 个人访问令牌：仅管理本人令牌。"""
    user = request.user
    allowed = allowed_scopes_for(user)
    actor_id = getattr(user, "id", None)
    actor_name = getattr(user, "username", "") or ""
    message = MESSAGES.get((request.GET.get("msg") or "").strip(), "")
    danger = False
    created = None
    form = {"name": "", "scopes": [], "days": str(PAT_DEFAULT_DAYS)}

    if request.method == "POST":
        action = (request.POST.get("action") or "create").strip()
        if action == "create":
            token_form = PatTokenForm(request.POST, allowed_scopes=allowed)
            form = token_form.page_data()
            if not token_form.is_valid():
                message, danger = token_form.first_error, True
            else:
                data = token_form.cleaned_data
                try:
                    raw, token = create_pat(
                        user, data["name"], data["scopes"], data["days"],
                        actor_id, actor_name,
                    )
                except ValueError as exc:
                    message, danger = str(exc), True
                else:
                    created = _created_payload(raw, token)
                    form = {"name": "", "scopes": [], "days": str(PAT_DEFAULT_DAYS)}
                    message = "令牌已签发；明文仅显示一次，请立即保存。"
        elif action in ("rotate", "revoke"):
            row = _own_token(request, request.POST.get("id") or request.POST.get("target"))
            if row is None:
                message, danger = "令牌不存在或无权操作。", True
            elif row.revoked:
                message, danger = "已吊销的令牌不可操作，请重新签发。", True
            elif action == "revoke":
                try:
                    revoke(str(row.id), actor_id, actor_name)
                except ValueError as exc:
                    message, danger = str(exc), True
                else:
                    return redirect(reverse("account_tokens") + "?msg=revoked")
            else:
                try:
                    raw, token = rotate(row.id, actor_id, actor_name)
                except ValueError as exc:
                    message, danger = str(exc), True
                else:
                    created = _created_payload(raw, token)
                    message = "令牌已轮换；原明文立即失效，请保存新明文。"

    queryset = (
        ApiToken.objects.select_related("user")
        .filter(kind=ApiToken.KIND_PAT, user_id=user.id)
        .order_by("-id")
    )
    day_value = str(form.get("days") or PAT_DEFAULT_DAYS)
    return render(request, "account/tokens.html", {
        "rows": _rows(queryset),
        "allowed_scopes": allowed,
        "scope_options": scope_options(form["scopes"], allowed=allowed),
        "day_options": [
            {"value": day, "label": "%d 天" % day, "selected": str(day) == day_value}
            for day in PAT_DAY_OPTIONS
        ],
        "form": form,
        "created": created,
        "message": message,
        "danger": danger,
        "default_days": PAT_DEFAULT_DAYS,
        "max_days": PAT_MAX_DAYS,
        "now": datetime.now(),
    })
