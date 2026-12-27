"""模板上下文：站点名、当前用户与两级导航。

导航结构（两级）：
    一级（顶部主栏）：内容生产 / 内容资源 / 组织流程 / 系统集成——点击**直接进入该组首个页面**（1 次点击）；
    二级（组内子栏）：当前组的页面清单（带图标），sticky 吸附在主栏下方。

这样「切换同一组内的页面」永远是 1 次点击；只有「跨组」才需要再点一次主栏，
而且主栏本身也是链接、带图标，不需要先展开菜单。
"""

from __future__ import annotations

import time
from pathlib import Path

from django.urls import NoReverseMatch, reverse

from django.conf import settings

from core import rbac, themes
from core.siteconfig import login_bg_css, login_bg_css_dark, login_bg_dark, site_logo, site_name

# 组内页面：url_name、标签、图标、归属该页面的 url_name 集合（用于高亮）、可见角色（None=所有人）
# 导航项按「权限」过滤，而不是按角色；None = 登录即可见
NAV_SECTIONS = (
    {
        "key": "content",
        "label": "内容生产",
        "icon": "bi-collection-play",
        "items": (
            ("docs_list", "稿件库", "bi-folder2-open",
             {"docs_list", "docs_new", "docs_edit", "docs_save", "docs_new_check",
              "docs_delete", "docs_review", "docs_review_action", "docs_review_correct",
              "docs_review_resubmit", "docs_edit_lock", "docs_batch_tag",
              "docs_batch_classify_preview", "docs_batch_classify_apply",
              "docs_classify_preview", "docs_history",
              "docs_batch_download", "docs_export_docx",
              "recycle_view", "recycle_restore", "recycle_purge",
              "docform_print", "docform_docx", "docform_pdf", "docform_xlsx"},
             "docs.view"),
            ("doc_search", "稿件检索", "bi-search", {"doc_search"}, "search.use"),
            ("scores", "稿件计分", "bi-star",
             {"scores", "scores_save", "score_save", "score_report"}, "scores.view"),
            ("rd_list", "节目单", "bi-list-ol",
             {"rd_list", "rd_edit", "rd_print", "rd_pdf", "rd_create", "rd_delete", "rd_meta",
              "rd_rules_save",
              "rd_apply_col", "rd_add_item", "rd_add_doc", "rd_add_docs",
              "rd_save_items", "rd_item_extra", "rd_delete_item", "rd_sync_item", "rd_sync_all",
              "rd_unlock", "rd_lock", "rd_snapshot_create",
              "rd_move_item", "rd_pick", "rd_options",
              "rd_append_docs", "rd_export", "rd_text", "rd_xlsx"},
             ("rundown.use", "rundown.edit")),
            ("publish_guide", "内容编发", "bi-send",
             {"publish_guide", "publish_extension_download"},
             ("docs.export", "templates.manage")),
        ),
    },
    {
        "key": "resources",
        "label": "内容资源",
        "icon": "bi-tags",
        "items": (
            ("tags_list", "标签库", "bi-tags",
             {"tags_list", "tag_rules", "tag_maint",
              "tag_cleanup", "tag_kindfix", "tag_typefix"}, "tags.manage"),
            ("columns_list", "栏目管理", "bi-bookmark",
             {"columns_list"}, "rundown.edit"),
            ("templates", "输出模板", "bi-layout-text-window",
             {"templates", "templates_type", "templates_tokens", "templates_bindings"}, "templates.manage"),
            # 编发主题是可复用的输出资源，从「内容编发」功能页搬到内容资源域统一管理；
            # 安装指引仍留在内容生产作为编发功能入口，两者互相跳转但不混成一个页面。
            ("publish_styles", "编发主题", "bi-palette",
             {"publish_styles", "publish_style_designer",
              "publish_designer_bootstrap", "publish_designer_preview",
              "publish_designer_save", "publish_designer_reset_preset"},
             "templates.manage"),
            # 冷/热存储池是内容资产的存放与归档方式，与标签、模板同属资源管理；
            # 入口仍在管理概览的工作台卡片中保留给有 sysinfo 的管理员。
            ("archive_view", "存储池管理", "bi-archive",
             {"archive_view", "archive_apply"}, "docs.archive.manage"),
        ),
    },
    {
        "key": "governance",
        "label": "组织流程",
        "icon": "bi-people",
        "items": (
            ("user_list", "账号管理", "bi-people",
             {"user_list", "user_new", "user_edit", "user_delete", "user_bulk"}, "users.manage"),
            ("roles_page", "权限设置", "bi-shield-lock", {"roles_page"}, "roles.manage"),
            ("review_flows", "审核流程", "bi-diagram-3", {"review_flows"}, "review.manage"),
        ),
    },
    {
        "key": "system",
        "label": "系统集成",
        "icon": "bi-gear",
        "items": (
            # 管理概览是管理中心首页；系统日志作为它的下钻子页，不再单独占用主导航。
            ("manage_home", "管理概览", "bi-speedometer2",
             {"manage_home", "system_logs"}, "sysinfo.view"),
            ("site_settings", "站点设置", "bi-sliders", {"site_settings"}, "site.manage"),
            ("api_tokens", "API 管理", "bi-key",
             {"api_tokens", "api_token_new", "api_token_edit", "api_docs",
              "oauth_clients", "oauth_client_new", "oauth_client_edit"}, "api.manage"),
        ),
    },
)

def _safe_reverse(name: str) -> str:
    try:
        return reverse(name)
    except NoReverseMatch:
        return ""


def _build_sections(user) -> list[dict]:
    sections = []
    for raw in NAV_SECTIONS:
        items = []
        for url_name, label, icon, matches, perm in raw["items"]:
            if perm:
                perms = perm if isinstance(perm, (tuple, list, set)) else (perm,)
                if not any(rbac.has_perm(user, p) for p in perms):
                    continue
            url = _safe_reverse(url_name)
            if not url:
                continue
            items.append({
                "url": url, "label": label, "icon": icon, "matches": matches, "name": url_name,
            })
        if items:
            sections.append({
                "key": raw["key"], "label": raw["label"], "icon": raw["icon"],
                "url": items[0]["url"], "items": items,
            })
    return sections


MOBILE_NAV_PRIORITY = ("docs_list", "doc_search", "rd_list", "publish_guide")
MYINFO_VIEWS = {"myinfo", "account_tokens", "account_authorizations"}


def _mobile_nav_items(sections: list[dict], view_name: str) -> list[dict]:
    """移动端底部核心导航：最多 3 个高频业务入口 + 我的。

    只从用户可见导航项中取，按业务优先级排序；缺少权限时自动回退到其它可见项。
    """
    by_name = {}
    ordered = []
    for section in sections:
        for item in section["items"]:
            if item["name"] not in by_name:
                by_name[item["name"]] = item
                ordered.append(item)
    picked: list[dict] = []
    used: set[str] = set()
    for name in MOBILE_NAV_PRIORITY:
        item = by_name.get(name)
        if item and item["url"] not in used:
            picked.append({
                "label": item["label"], "icon": item["icon"], "url": item["url"],
                "active": bool(item.get("active")),
            })
            used.add(item["url"])
        if len(picked) >= 3:
            break
    for item in ordered:
        if len(picked) >= 3:
            break
        if item["url"] in used:
            continue
        picked.append({
            "label": item["label"], "icon": item["icon"], "url": item["url"],
            "active": bool(item.get("active")),
        })
        used.add(item["url"])
    mine = _safe_reverse("myinfo")
    if mine:
        picked.append({
            "label": "我的",
            "icon": "bi-person",
            "url": mine,
            "active": view_name in MYINFO_VIEWS or view_name.startswith("account_"),
        })
    return picked


def landing_url(user) -> str:
    """登录落地/首页/403/404 的回退地址：首个可见导航项，否则个人资料页。"""
    sections = _build_sections(user) if getattr(user, "is_authenticated", False) else []
    if sections and sections[0]["items"]:
        return sections[0]["url"]
    if getattr(user, "is_authenticated", False):
        return _safe_reverse("myinfo") or "/"
    return _safe_reverse("login") or "/"


_ASSET_CACHE = {"at": 0.0, "version": ""}
_ASSET_TTL_SECONDS = 30.0


def _asset_version() -> str:
    """静态样式/脚本的缓存指纹（static 下 css/js/mjs/wasm 的最新 mtime）。

    登录页这类布局改动如果被浏览器缓存住旧 app.css，会出现「背景只铺一条、卡片全宽」
    的假故障（服务端已正确渲染）。带上 ?v= 后改样式即自动失效。
    只取 app.css 时，改 JS（如 batchops.js）版本号不变，浏览器会继续用旧脚本，
    因此改为扫描全部脚本样式，任一文件更新即换指纹。

    扫描结果在进程内缓存 30 秒：避免每个请求都 rglob + stat 全目录；
    发布后最多 30 秒生效（多 worker 各自计时）。
    """
    cached = _ASSET_CACHE
    now = time.monotonic()
    if cached["version"] and now - cached["at"] < _ASSET_TTL_SECONDS:
        return cached["version"]
    static_dir = Path(settings.BASE_DIR) / "static"
    try:
        latest = max(
            path.stat().st_mtime
            for path in static_dir.rglob("*")
            if path.suffix in (".css", ".js", ".mjs", ".wasm")
        )
        version = str(int(latest))
    except (OSError, ValueError):
        version = settings.APP_VERSION
    cached["at"] = now
    cached["version"] = version
    return version


def site(request):
    user = getattr(request, "user", None)
    view_name = getattr(getattr(request, "resolver_match", None), "url_name", "") or ""

    sections = _build_sections(user) if getattr(user, "is_authenticated", False) else []
    active_section = None
    active_item = None
    for section in sections:
        for item in section["items"]:
            if view_name and view_name in item["matches"]:
                active_section, active_item = section, item
                break
        if active_section:
            break

    # 给模板一个现成的 active 标记，避免模板里再做集合判断
    for section in sections:
        for item in section["items"]:
            item["active"] = item is active_item

    # 每个请求算一次权限集：模板里统一用 `{% if 'docs.delete' in permissions %}`
    # （Django 模板不支持带参数调用，因此不用 `can(...)`）
    permissions = rbac.permissions_for(user)

    # 主题：账号自选 → 站点默认 → 天蓝；?theme= 仅供已登录用户预览
    theme_key, theme_is_user = themes.resolve(
        user, (request.GET.get("theme") or "").strip()
    )

    return {
        "site_name": site_name(),
        "site_logo": site_logo(),
        "login_bg_css": login_bg_css(),
        "login_bg_css_dark": login_bg_css_dark(),
        "login_bg_dark": login_bg_dark(),
        "theme": theme_key,
        "theme_style": themes.token_style(theme_key),
        "theme_is_user": theme_is_user,
        "theme_options": themes.options(),
        "current_user": user,
        "landing_url": landing_url(user) if getattr(user, "is_authenticated", False) else "",
        "nav_sections": sections,
        "mobile_nav": _mobile_nav_items(sections, view_name)
        if getattr(user, "is_authenticated", False) else [],
        "active_nav": active_section["key"] if active_section else "",
        "active_section": active_section,
        "permissions": permissions,
        # 账号页（登录/注册/找回密码）自身已有引导按钮，顶栏不再重复展示
        "auth_page": view_name in ("login", "register", "findpass"),
        # 页脚：版本与并行试运行标识
        "app_version": settings.APP_VERSION,
        "asset_version": _asset_version(),
        "parallel_mode": settings.PARALLEL_MODE,
    }
