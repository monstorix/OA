"""API v1 路由（只读）。契约见 HANDOVER/14-对外API契约.md。

路径按契约不带尾斜杠；同时挂一份带斜杠的别名，避免客户端习惯性补 `/` 时 404。
"""

from django.urls import path

from core.api import views

app_name = "api_v1"

urlpatterns = [
    path("docs", views.docs_list, name="docs_list"),
    path("docs/", views.docs_list),
    path("docs/<int:doc_id>", views.doc_detail, name="doc_detail"),
    path("docs/<int:doc_id>/", views.doc_detail),
    path("docs/<int:doc_id>/content", views.doc_content, name="doc_content"),
    path("docs/<int:doc_id>/content/", views.doc_content),
    path("rundowns/<int:rundown_id>", views.rundown_detail, name="rundown_detail"),
    path("rundowns/<int:rundown_id>/", views.rundown_detail),
    path("docforms/<int:doc_id>", views.docform_detail, name="docform_detail"),
    path("docforms/<int:doc_id>/", views.docform_detail),
]
