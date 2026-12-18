"""标签三维路由（v2）。"""

from django.urls import path

from core import tags_views

urlpatterns = [
    path("", tags_views.tag_list, name="tags_list"),
    path("rules/", tags_views.tag_rules, name="tag_rules"),
    path("attach/", tags_views.tag_attach, name="tag_attach"),
    path("attach/apply/", tags_views.tag_attach_apply, name="tag_attach_apply"),
    path("maint/", tags_views.tag_maint, name="tag_maint"),
    path("cleanup/", tags_views.tag_cleanup, name="tag_cleanup"),
    path("add/", tags_views.tag_add, name="tag_add"),
    path("<int:tag_id>/save/", tags_views.tag_save, name="tag_save"),
    path("<int:tag_id>/delete/", tags_views.tag_delete, name="tag_delete"),
    path("kindfix/", tags_views.tag_kindfix, name="tag_kindfix"),
    path("typefix/", tags_views.tag_typefix, name="tag_typefix"),
    path("platform/add/", tags_views.tag_platform_add, name="tag_platform_add"),
    path("platform/<str:code>/save/", tags_views.tag_platform_save, name="tag_platform_save"),
    path("platform/<str:code>/toggle/", tags_views.tag_platform_toggle, name="tag_platform_toggle"),
    path("platform/<str:code>/delete/", tags_views.tag_platform_delete, name="tag_platform_delete"),
    path("platform/<str:code>/migrate/", tags_views.tag_platform_migrate, name="tag_platform_migrate"),
]
