"""稿件域路由（v2）。"""

from django.urls import path

from core import docs_edit, docs_export, docs_list

urlpatterns = [
    path("", docs_list.doc_list, name="docs_list"),
    path("new/", docs_edit.doc_edit, {"doc_id": 0}, name="docs_new"),
    path("new-check/", docs_edit.docs_new_check, name="docs_new_check"),
    path("classify/preview/", docs_edit.docs_classify_preview, name="docs_classify_preview"),
    path("<int:doc_id>/edit/", docs_edit.doc_edit, name="docs_edit"),
    path("<int:doc_id>/edit-lock/", docs_edit.doc_edit_lock, name="docs_edit_lock"),
    path("<int:doc_id>/history/", docs_edit.doc_history, name="docs_history"),
    path("print/", docs_export.doc_print, name="docs_print"),
    path("<int:doc_id>/print/", docs_export.doc_print, name="docs_print_doc"),
    path("save/<int:doc_id>/", docs_edit.doc_save, name="docs_save"),
    path("batch/download/", docs_export.doc_batch_download, name="docs_batch_download"),
    path("export/docx/", docs_export.doc_export_docx, name="docs_export_docx"),
    path("batch/tag/", docs_list.doc_batch_tag, name="docs_batch_tag"),
    path(
        "batch/classify/preview/",
        docs_list.docs_batch_classify_preview,
        name="docs_batch_classify_preview",
    ),
    path(
        "batch/classify/",
        docs_list.docs_batch_classify_apply,
        name="docs_batch_classify_apply",
    ),
    path("<int:doc_id>/delete/", docs_list.doc_delete, name="docs_delete"),
    path("recycle/", docs_list.recycle_view, name="recycle_view"),
    path("recycle/<int:doc_id>/restore/", docs_list.recycle_restore, name="recycle_restore"),
    path("recycle/<int:doc_id>/purge/", docs_list.recycle_purge, name="recycle_purge"),
    path("archive/", docs_list.archive_view, name="archive_view"),
    path("archive/apply/", docs_list.archive_apply, name="archive_apply"),
    path("<int:doc_id>/review/<int:st>/", docs_list.doc_review, name="docs_review"),
    path("<int:doc_id>/review/", docs_list.doc_review_action, name="docs_review_action"),
    path("<int:doc_id>/review/correct/", docs_list.doc_review_correct, name="docs_review_correct"),
    path(
        "<int:doc_id>/review/comment/<int:review_id>/",
        docs_list.doc_review_comment_correct,
        name="docs_review_comment_correct",
    ),
    path("<int:doc_id>/rollback/", docs_edit.doc_rollback, name="docs_rollback"),
    path("<int:doc_id>/resubmit/", docs_list.doc_review_resubmit, name="docs_review_resubmit"),
]
