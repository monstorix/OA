"""标签三维路由（v2）。"""

from django.urls import path

from core import tags_views

urlpatterns = [
    path("", tags_views.tag_list, name="tags_list"),
    path("add/", tags_views.tag_add, name="tag_add"),
    path("<int:tag_id>/save/", tags_views.tag_save, name="tag_save"),
    path("<int:tag_id>/delete/", tags_views.tag_delete, name="tag_delete"),
    path("kindfix/", tags_views.tag_kindfix, name="tag_kindfix"),
    path("typefix/", tags_views.tag_typefix, name="tag_typefix"),
    path("platform/save/", tags_views.tag_platform_save, name="tag_platform_save"),
]
