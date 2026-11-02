"""模板与栏目管理路由（v2）。"""

from django.urls import path

from core import template_views

urlpatterns = [
    path("", template_views.template_page, name="templates"),
]
