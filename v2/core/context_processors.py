"""模板上下文：站点名与当前用户。"""

from core.siteconfig import site_name


def site(request):
    return {
        "site_name": site_name(),
        "current_user": getattr(request, "user", None),
    }
