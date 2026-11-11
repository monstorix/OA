"""审播单路由（v2）。"""

from django.urls import path

from core import docform_output

urlpatterns = [
    path("print/", docform_output.docform_print, name="docform_print"),
    path("proof/", docform_output.docform_proof_data, name="docform_proof_data"),
    path("xlsx/", docform_output.docform_xlsx, name="docform_xlsx"),
    path("docx/", docform_output.docform_docx, name="docform_docx"),
    path("pdf/", docform_output.docform_pdf, name="docform_pdf"),
]
