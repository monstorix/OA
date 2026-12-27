"""模板工作台路由（v2）。"""

from django.urls import path

from core import template_views

urlpatterns = [
    path("", template_views.template_page, name="templates"),
    path("type/<str:code>/", template_views.template_type_detail, name="templates_type"),
    path("tokens/", template_views.template_tokens, name="templates_tokens"),
    path("bindings/", template_views.template_bindings, name="templates_bindings"),
    path("columns/", template_views.template_columns, name="templates_columns"),
]
