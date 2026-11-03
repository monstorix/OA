"""核心域路由。"""

from django.urls import include, path, re_path
from django.views.generic import RedirectView

from core import account_views, score_views, search_views, user_views, views

urlpatterns = [
    path("", views.home, name="home"),
    path("search/", search_views.doc_search, name="doc_search"),
    path("register/", account_views.register_view, name="register"),
    path("findpass/", account_views.findpass_view, name="findpass"),
    path("myinfo/", account_views.myinfo_view, name="myinfo"),
    path("register.asp", RedirectView.as_view(pattern_name="register", permanent=False)),
    path("findpass.asp", RedirectView.as_view(pattern_name="findpass", permanent=False)),
    path("myinfo.asp", RedirectView.as_view(pattern_name="myinfo", permanent=False)),
    path("docs/", include("core.docs_urls")),
    path("tags/", include("core.tags_urls")),
    path("rundown/", include("core.rundown_urls")),
    path("docform/", include("core.docform_urls")),
    path("migrate/", include("core.migrate_urls")),
    path("templates/", include("core.template_urls")),
    path("scores/", score_views.score_page, name="scores"),
    path("scores/save/", score_views.score_save, name="scores_save"),
    path("scores/report/", score_views.score_report, name="score_report"),
    path("users/", include("core.user_urls")),
    path("manage/", user_views.manage_home, name="manage_home"),
    path("site/", user_views.site_settings, name="site_settings"),
    # 旧浏览器承接页（中间件命中 IE 时就地渲染；此路由供「仍要访问」与直链使用）
    path("legacy/", views.legacy_page, name="legacy"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("healthz", views.health, name="health"),
    path("keepalive/", views.keepalive, name="keepalive"),
    # 旧站 js/DocEdit.js 以相对路径 fetch("keepalive.asp")，解析结果带目录前缀
    # （/docs/new/keepalive.asp 等），故按后缀匹配，末位兜底。
    re_path(r"^.*keepalive\.asp$", views.keepalive),
]
