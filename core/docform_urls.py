"""审播单路由（v2）。"""

from django.urls import path

from core import docform_views

urlpatterns = [
    path("", docform_views.docform_picker, name="docform_picker"),
    path("meta/", docform_views.docform_meta, name="docform_meta"),
    path("print/", docform_views.docform_print, name="docform_print"),
    path("xlsx/", docform_views.docform_xlsx, name="docform_xlsx"),
    path("docx/", docform_views.docform_docx, name="docform_docx"),
    path("pdf/", docform_views.docform_pdf, name="docform_pdf"),
]
