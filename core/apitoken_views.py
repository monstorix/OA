"""API 管理页：命令行 `apitoken` 的 GUI 薄包装（create / list / revoke）。

页面不自己实现签发逻辑：校验、到期解析与写入都走 `core.api.tokens`，
与 CLI 共用同一套口径（同样拒绝未知 scope、同样只存 SHA-256、明文只显示一次）。
"""

from __future__ import annotations

from django.shortcuts import redirect, render
from django.urls import reverse

from core.api import ALL_SCOPES
from core.api.http import fmt_datetime
from core.api.tokens import create, list_rows, revoke
from core.common import paginate
from core.decorators import require_perm, role_required

PAGE_SIZE = 20
FILTERS = (
    ("active", "有效"),
    ("revoked", "已吊销"),
    ("expired", "已过期"),
    ("all", "全部"),
)

SCOPE_LABELS = {
    "docs.read": "稿件元数据（列表 / 详情）",
    "docs.text": "稿件正文（html / plain / paragraphs）",
    "rundowns.read": "播出串联单",
}

MESSAGES = {
    "revoked": "令牌已吊销，调用方下一次请求将收到 401。",
}


def _form_defaults() -> dict:
    return {"name": "", "scopes": ["docs.read"], "expires": ""}


def _status(row: dict) -> tuple[str, str]:
    if row["revoked"]:
        return "已吊销", "theme-danger"
    if row["expired"]:
        return "已过期", "theme-warning"
    return "有效", "theme-success"


def _rows() -> list[dict]:
    rows = []
    for row in list_rows():
        status, status_class = _status(row)
        rows.append({
            "id": row["id"],
            "name": row["name"],
            "scopes": row["scopes"],
            "created_text": fmt_datetime(row["created_at"]) or "-",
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


def _filter_rows(rows: list[dict], show: str) -> list[dict]:
    if show == "all":
        return rows
    if show == "revoked":
        return [row for row in rows if row["revoked"]]
    if show == "expired":
        return [
            row for row in rows
            if not row["revoked"] and row["expired"]
        ]
    return [
        row for row in rows
        if not row["revoked"] and not row["expired"]
    ]


def _counts(rows: list[dict]) -> dict[str, int]:
    return {
        "active": sum(1 for row in rows if not row["revoked"] and not row["expired"]),
        "revoked": sum(1 for row in rows if row["revoked"]),
        "expired": sum(1 for row in rows if not row["revoked"] and row["expired"]),
        "all": len(rows),
    }


@role_required()
def api_tokens(request):
    denied = require_perm(request, "api.manage", raise_exception=True)
    if denied:
        return denied

    message = MESSAGES.get((request.GET.get("msg") or "").strip(), "")
    danger = False
    created = None
    form = _form_defaults()
    show = _show_param(request)

    if request.method == "POST":
        action = (request.POST.get("action") or "create").strip()
        if action == "revoke":
            try:
                revoke(request.POST.get("target") or "")
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                return redirect(reverse("api_tokens") + "?show=revoked&msg=revoked")
        else:
            form = {
                "name": (request.POST.get("name") or "").strip(),
                "scopes": request.POST.getlist("scopes"),
                "expires": (request.POST.get("expires") or "").strip(),
            }
            try:
                raw, token = create(form["name"], form["scopes"], form["expires"])
            except ValueError as exc:
                message, danger = str(exc), True
            else:
                created = {
                    "raw": raw,
                    "id": token.id,
                    "name": token.name,
                    "scopes": ", ".join(token.scopes.split(",")) or "-",
                    "expires_at": fmt_datetime(token.expires_at) or "不过期",
                }
                form = _form_defaults()

    scope_options = [
        {
            "key": key,
            "label": SCOPE_LABELS.get(key, key),
            "checked": key in form["scopes"],
        }
        for key in ALL_SCOPES
    ]
    all_rows = _rows()
    counts = _counts(all_rows)
    filtered = _filter_rows(all_rows, show)
    rows, page, total_pages, total = paginate(
        filtered, request.GET.get("page"), PAGE_SIZE)
    filter_options = [
        {"key": key, "label": label, "count": counts[key]}
        for key, label in FILTERS
    ]
    show_label = dict(FILTERS).get(show, "有效")

    return render(
        request,
        "users/api_tokens.html",
        {
            "form": form,
            "scope_options": scope_options,
            "rows": rows,
            "counts": counts,
            "show": show,
            "show_label": show_label,
            "filter_options": filter_options,
            "page": page,
            "total_pages": total_pages,
            "total": total,
            "page_base": "?show=%s&page=" % show,
            "created": created,
            "message": message,
            "danger": danger,
        },
    )
