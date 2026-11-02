"""稿件域路由（v2）。"""

from django.urls import path

from core import docs_views, search_views

urlpatterns = [
    path("", docs_views.doc_list, name="docs_list"),
    path("new/", docs_views.doc_edit, {"doc_id": 0}, name="docs_new"),
    path("<int:doc_id>/edit/", docs_views.doc_edit, name="docs_edit"),
    path("<int:doc_id>/preview/", search_views.doc_preview, name="doc_preview"),
    path("save/<int:doc_id>/", docs_views.doc_save, name="docs_save"),
    path("<int:doc_id>/delete/", docs_views.doc_delete, name="docs_delete"),
    path("<int:doc_id>/review/<int:st>/", docs_views.doc_review, name="docs_review"),
]
