"""系统日志页：跨模块管理操作的可筛选只读列表。"""

from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import render
from django.urls import reverse

from core import syslog
from core.common import PAGE_SIZE, paginate, parse_date
from core.decorators import require_perm
from core.models import SystemLog


@login_required
def system_logs(request):
    denied = require_perm(request, "sysinfo.view", raise_exception=True)
    if denied:
        return denied

    category = (request.GET.get("category") or "").strip()
    if category not in syslog.CATEGORY_LABELS:
        category = ""
    actor = (request.GET.get("actor") or "").strip()
    keyword = (request.GET.get("q") or "").strip()
    date_from_raw = (request.GET.get("from") or "").strip()
    date_to_raw = (request.GET.get("to") or "").strip()
    date_from = parse_date(date_from_raw)
    date_to = parse_date(date_to_raw)
    errors = []
    if date_from_raw and date_from is None:
        errors.append("起始日期格式无效，已忽略")
    if date_to_raw and date_to is None:
        errors.append("结束日期格式无效，已忽略")

    queryset = SystemLog.objects.defer("detail")
    if category:
        queryset = queryset.filter(category=category)
    if actor:
        queryset = queryset.filter(actor_name__icontains=actor)
    if keyword:
        queryset = queryset.filter(
            Q(summary__icontains=keyword)
            | Q(target_label__icontains=keyword)
            | Q(actor_name__icontains=keyword)
        )
    if date_from:
        queryset = queryset.filter(
            created_at__gte=datetime.combine(date_from, datetime.min.time())
        )
    if date_to:
        queryset = queryset.filter(
            created_at__lt=datetime.combine(
                date_to + timedelta(days=1), datetime.min.time()
            )
        )

    logs, page, total_pages, total = paginate(
        queryset.order_by("-id"), request.GET.get("page"), PAGE_SIZE
    )
    for log in logs:
        syslog.decorate(log)

    params = {}
    if category:
        params["category"] = category
    if actor:
        params["actor"] = actor
    if keyword:
        params["q"] = keyword
    if date_from:
        params["from"] = date_from.isoformat()
    if date_to:
        params["to"] = date_to.isoformat()
    page_base = ("?" + urlencode(params) + "&page=") if params else "?page="

    return render(
        request,
        "core/logs.html",
        {
            "logs": logs,
            "page": page,
            "total_pages": total_pages,
            "total": total,
            "page_url": reverse("system_logs"),
            "page_base": page_base,
            "category": category,
            "category_options": [
                {"key": "", "label": "全部分类"},
                *[
                    {"key": key, "label": label}
                    for key, label in syslog.CATEGORY_CHOICES
                ],
            ],
            "actor": actor,
            "q": keyword,
            "date_from": date_from.isoformat() if date_from else "",
            "date_to": date_to.isoformat() if date_to else "",
            "has_filter": bool(params),
            "filter_error": "；".join(errors),
        },
    )
