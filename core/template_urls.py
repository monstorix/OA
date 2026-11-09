"""模板与栏目管理路由（v2）。"""

from django.urls import path

from core import template_views

urlpatterns = [
    path("", template_views.template_page, name="templates"),
    path("type/<str:code>/", template_views.template_type_detail, name="templates_type"),
    path("tokens/", template_views.template_tokens, name="templates_tokens"),
    path("legacy/", template_views.template_legacy, name="templates_legacy"),
]
