"""核心域路由。"""

from django.urls import include, path

from core import search_views, views

urlpatterns = [
    path("", views.home, name="home"),
    path("search/", search_views.doc_search, name="doc_search"),
    path("docs/", include("core.docs_urls")),
    path("tags/", include("core.tags_urls")),
    path("rundown/", include("core.rundown_urls")),
    path("docform/", include("core.docform_urls")),
    path("migrate/", include("core.migrate_urls")),
    path("templates/", include("core.template_urls")),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("healthz", views.health, name="health"),
]
