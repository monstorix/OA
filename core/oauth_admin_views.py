"""OAuth 应用网页管理（归入 API 管理页内分区，权限复用 api.manage）。

能力与 ``manage.py oauthclient`` / ``core.oauth`` 对齐：登记/编辑应用、允许 scope、
回调地址、停用/启用、轮换密钥（明文只显示一次）、查看并吊销用户授权与令牌。
所有变更写系统日志（category=api），日志与页面都不显示密钥/令牌明文。
"""

from __future__ import annotations

from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core import oauth
from core.api.http import fmt_datetime
from core.api.scopes import label_for, scope_options
from core.decorators import require_perm
from core.forms import OAuthClientForm
from core.models import OAuthClient, OAuthGrant, OAuthToken

MESSAGES = {
    "updated": "应用设置已保存；允许 scope 的收窄对后续请求立即生效。",
    "enabled": "应用已启用。",
    "disabled": "应用已停用，相关访问令牌与刷新令牌已全部吊销。",
    "tokens_revoked": "已吊销该应用的全部令牌。",
    "grants_revoked": "已撤销该应用的全部用户授权，并吊销相关令牌。",
    "grant_revoked": "已撤销该授权，并吊销该用户在本应用下的令牌。",
    "token_revoked": "已吊销该令牌（同组刷新令牌一并失效）。",
}


def _split_scopes(raw: str) -> list[str]:
    return [item for item in (raw or "").split(",") if item]


def _scope_labels(raw: str) -> str:
    scopes = _split_scopes(raw)
    return "、".join(label_for(scope) for scope in scopes) or "-"


def _count_map(queryset, key: str = "client_id") -> dict[int, int]:
    return dict(queryset.values_list(key).annotate(total=Count("id")))


def _client_rows():
    clients = list(OAuthClient.objects.order_by("id"))
    grants = _count_map(OAuthGrant.objects.filter(revoked_at__isnull=True))
    tokens = _count_map(OAuthToken.objects.filter(revoked=False))
    rows = []
    for client in clients:
        rows.append({
            "id": client.id,
            "client_id": client.client_id,
            "name": client.name,
            "is_public": client.is_public,
            "type_label": "公开" if client.is_public else "机密",
            "enabled": client.enabled,
            "scopes": _split_scopes(client.allowed_scopes),
            "scope_items": [
                {"key": key, "label": label_for(key)}
                for key in _split_scopes(client.allowed_scopes)
            ],
            "scope_labels": _scope_labels(client.allowed_scopes),
            "redirect_count": len(client.redirect_uris or []),
            "grant_count": grants.get(client.id, 0),
            "token_count": tokens.get(client.id, 0),
            "created_text": fmt_datetime(client.created_at) or "-",
            "updated_text": fmt_datetime(client.updated_at) or "-",
        })
    return rows


def _form_defaults() -> dict:
    return {
        "name": "",
        "client_id": "",
        "is_public": True,
        "scopes": ["docs.read", "docs.text"],
        "redirect_uris": "",
    }


def _form_from_client(client) -> dict:
    return {
        "name": client.name,
        "client_id": client.client_id,
        "is_public": client.is_public,
        "scopes": _split_scopes(client.allowed_scopes),
        "redirect_uris": "\n".join(client.redirect_uris or []),
    }


def _form_context(form: dict) -> dict:
    opts = scope_options(form["scopes"])
    return {
        "scope_options": opts,
        "selected_scopes": [item for item in opts if item["checked"]],
        "redirect_count": len([
            line for line in (form.get("redirect_uris") or "").splitlines() if line.strip()
        ]),
    }


def _created_payload(raw_secret: str, client) -> dict:
    return {
        "secret": raw_secret,
        "id": client.id,
        "name": client.name,
        "client_id": client.client_id,
        "is_public": client.is_public,
        "edit_url": reverse("oauth_client_edit", args=[client.id]),
    }


def _grant_rows(client) -> list[dict]:
    rows = []
    grants = (
        OAuthGrant.objects.filter(client=client)
        .select_related("user")
        .order_by("-id")[:100]
    )
    for grant in grants:
        rows.append({
            "id": grant.id,
            "user": getattr(grant.user, "username", "") or "-",
            "scopes": grant.scopes,
            "scope_labels": _scope_labels(grant.scopes),
            "created_text": fmt_datetime(grant.created_at) or "-",
            "updated_text": fmt_datetime(grant.updated_at) or "-",
            "revoked": grant.revoked_at is not None,
            "revoked_text": fmt_datetime(grant.revoked_at) or "",
        })
    return rows


def _token_rows(client) -> list[dict]:
    now = datetime.now()
    rows = []
    tokens = (
        OAuthToken.objects.filter(client=client)
        .select_related("user")
        .order_by("-id")[:100]
    )
    for token in tokens:
        expired = token.access_expires_at <= now
        if token.revoked:
            status, status_class = "已吊销", "theme-danger"
        elif expired:
            status, status_class = "已过期", "theme-warning"
        else:
            status, status_class = "有效", "theme-success"
        rows.append({
            "id": token.id,
            "user": getattr(token.user, "username", "") or "-",
            "scopes": token.scopes,
            "scope_labels": _scope_labels(token.scopes),
            "created_text": fmt_datetime(token.created_at) or "-",
            "access_expires_text": fmt_datetime(token.access_expires_at) or "-",
            "refresh_expires_text": fmt_datetime(token.refresh_expires_at) or "-",
            "last_used_text": fmt_datetime(token.last_used_at) or "从未使用",
            "revoked": token.revoked,
            "expired": expired,
            "status": status,
            "status_class": status_class,
        })
    return rows


@login_required
def oauth_clients(request):
    """OAuth 应用列表。"""
    require_perm(request, "api.manage", raise_exception=True)
    message = MESSAGES.get((request.GET.get("msg") or "").strip(), "")
    return render(request, "users/oauth_clients.html", {
        "rows": _client_rows(),
        "message": message,
        "danger": False,
        "api_tab": "oauth",
    })


@login_required
def oauth_client_new(request):
    """登记 OAuth 应用；机密客户端密钥仅在本页显示一次。"""
    require_perm(request, "api.manage", raise_exception=True)
    form = _form_defaults()
    created = None
    message = ""
    danger = False
    if request.method == "POST":
        client_form = OAuthClientForm(request.POST)
        form = client_form.page_data()
        if not client_form.is_valid():
            message, danger = client_form.first_error, True
        else:
            cleaned = client_form.cleaned_data
            try:
                raw_secret, client = oauth.create_client(
                    cleaned["name"],
                    cleaned["scopes"],
                    redirect_uris=cleaned["redirect_uris"],
                    is_public=cleaned["is_public"],
                    client_id=cleaned["client_id"],
                    actor=request.user,
                )
            except (ValueError, oauth.OAuthError) as exc:
                message, danger = getattr(exc, "description", str(exc)), True
            else:
                created = _created_payload(raw_secret, client)
                form = _form_defaults()
                message = (
                    "应用已登记；密钥仅显示一次，请立即保存。"
                    if raw_secret else "公开客户端已登记，不使用密钥。"
                )
    context = {"form": form, "created": created, "message": message, "danger": danger, "api_tab": "oauth"}
    context.update(_form_context(form))
    return render(request, "users/oauth_client_new.html", context)


@login_required
def oauth_client_edit(request, client_id: int):
    """编辑 OAuth 应用，并查看/吊销用户授权与令牌。"""
    require_perm(request, "api.manage", raise_exception=True)
    row = get_object_or_404(OAuthClient, pk=client_id)
    form = _form_from_client(row)
    created = None
    message = MESSAGES.get((request.GET.get("msg") or "").strip(), "")
    danger = False
    actor = request.user

    if request.method == "POST":
        action = (request.POST.get("action") or "update").strip()
        if action == "update":
            client_form = OAuthClientForm(request.POST)
            form = client_form.page_data()
            if not client_form.is_valid():
                message, danger = client_form.first_error, True
            else:
                cleaned = client_form.cleaned_data
                try:
                    oauth.update_client(
                        row, cleaned["name"], cleaned["scopes"],
                        redirect_uris=cleaned["redirect_uris"], actor=actor,
                    )
                except (ValueError, oauth.OAuthError) as exc:
                    message, danger = getattr(exc, "description", str(exc)), True
                else:
                    return redirect(
                        reverse("oauth_client_edit", args=[row.id]) + "?msg=updated"
                    )
        elif action == "rotate_secret":
            try:
                raw_secret, row = oauth.rotate_client_secret(row, actor=actor)
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                created = _created_payload(raw_secret, row)
                message, danger = "应用密钥已轮换，旧密钥立即失效。", False
                form = _form_from_client(row)
        elif action == "toggle":
            try:
                oauth.set_client_enabled(row, not row.enabled, actor=actor)
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                msg = "enabled" if row.enabled else "disabled"
                return redirect(
                    reverse("oauth_client_edit", args=[row.id]) + "?msg=%s" % msg
                )
        elif action == "revoke_tokens":
            oauth.revoke_client_tokens(row, actor=actor)
            return redirect(
                reverse("oauth_client_edit", args=[row.id]) + "?msg=tokens_revoked"
            )
        elif action == "revoke_grants":
            oauth.revoke_client_grants(row, actor=actor)
            return redirect(
                reverse("oauth_client_edit", args=[row.id]) + "?msg=grants_revoked"
            )
        elif action == "revoke_grant":
            try:
                oauth.admin_revoke_grant(request.POST.get("grant_id"), actor=actor)
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                return redirect(
                    reverse("oauth_client_edit", args=[row.id]) + "?msg=grant_revoked"
                )
        elif action == "revoke_token":
            token_row = OAuthToken.objects.select_related("client", "user").filter(
                pk=request.POST.get("token_id") or 0, client_id=row.id
            ).first()
            try:
                oauth.revoke_token_row(token_row, actor=actor)
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                return redirect(
                    reverse("oauth_client_edit", args=[row.id]) + "?msg=token_revoked"
                )
        else:
            message, danger = "请求操作无效。", True

    grants = _grant_rows(row)
    tokens = _token_rows(row)
    context = {
        "client": row,
        "form": form,
        "grants": grants,
        "tokens": tokens,
        "active_grant_count": sum(1 for item in grants if not item["revoked"]),
        "active_token_count": sum(
            1 for item in tokens if not item["revoked"] and not item["expired"]
        ),
        "created": created,
        "message": message,
        "danger": danger,
        "api_tab": "oauth",
    }
    context.update(_form_context(form))
    return render(request, "users/oauth_client_edit.html", context)
