"""稿件域路由（v2）。"""

from django.urls import path

from core import docs_views, search_views

urlpatterns = [
    path("", docs_views.doc_list, name="docs_list"),
    path("new/", docs_views.doc_edit, {"doc_id": 0}, name="docs_new"),
    path("new-check/", docs_views.docs_new_check, name="docs_new_check"),
    path("<int:doc_id>/edit/", docs_views.doc_edit, name="docs_edit"),
    path("<int:doc_id>/edit-lock/", docs_views.doc_edit_lock, name="docs_edit_lock"),
    path("<int:doc_id>/preview/", search_views.doc_preview, name="doc_preview"),
    path("save/<int:doc_id>/", docs_views.doc_save, name="docs_save"),
    path("batch/download/", docs_views.doc_batch_download, name="docs_batch_download"),
    path("export/docx/", docs_views.doc_export_docx, name="docs_export_docx"),
    path("batch/tag/", docs_views.doc_batch_tag, name="docs_batch_tag"),
    path("<int:doc_id>/delete/", docs_views.doc_delete, name="docs_delete"),
    path("<int:doc_id>/review/<int:st>/", docs_views.doc_review, name="docs_review"),
]
