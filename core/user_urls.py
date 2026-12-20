"""用户管理与站点设置路由。"""

from django.urls import path

from core import user_views

urlpatterns = [
    path("", user_views.user_list, name="user_list"),
    path("new/", user_views.user_new, name="user_new"),
    path("<int:uid>/edit/", user_views.user_edit, name="user_edit"),
    path("<int:uid>/delete/", user_views.user_delete, name="user_delete"),
    path("bulk/", user_views.user_bulk, name="user_bulk"),
]
