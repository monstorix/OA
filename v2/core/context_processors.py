"""模板上下文：站点名、当前用户与导航分组。"""

from core.siteconfig import site_name

NAV_GROUPS = {
    "content": {
        "docs_list", "docs_new", "docs_edit", "docs_save", "doc_preview",
        "doc_search", "scores", "score_report",
        "docform_picker", "docform_print",
        "rd_list", "rd_create", "rd_edit", "rd_print",
    },
    "resources": {
        "tags_list", "tag_attach", "tag_attach_apply", "tag_maint", "templates",
    },
    "system": {
        "manage_home", "user_list", "user_new", "user_edit",
        "site_settings", "migrate",
    },
    "account": {"myinfo", "register", "findpass", "login"},
}


def site(request):
    view_name = getattr(getattr(request, "resolver_match", None), "url_name", "") or ""
    active_nav = ""
    for group, names in NAV_GROUPS.items():
        if view_name in names:
            active_nav = group
            break
    return {
        "site_name": site_name(),
        "current_user": getattr(request, "user", None),
        "active_nav": active_nav,
    }
