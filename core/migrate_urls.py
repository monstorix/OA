"""迁移数据体检路由（v2）。"""

from django.urls import path

from core import migrate_views

urlpatterns = [
    path("", migrate_views.migrate_page, name="migrate"),
    path("oldmig/", migrate_views.migrate_oldmig, name="migrate_oldmig"),
    path("assign/", migrate_views.migrate_assign, name="migrate_assign"),
]
