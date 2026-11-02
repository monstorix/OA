"""播出串联单路由（v2）。"""

from django.urls import path

from core import rundown_views

urlpatterns = [
    path("", rundown_views.rd_list, name="rd_list"),
    path("create/", rundown_views.rd_create, name="rd_create"),
    path("pick/", rundown_views.rd_pick, name="rd_pick"),
    path("options/", rundown_views.rd_options, name="rd_options"),
    path("append-docs/", rundown_views.rd_append_docs, name="rd_append_docs"),
    path("export/", rundown_views.rd_export, name="rd_export"),
    path("<int:rd_id>/edit/", rundown_views.rd_edit, name="rd_edit"),
    path("<int:rd_id>/meta/", rundown_views.rd_meta, name="rd_meta"),
    path("<int:rd_id>/apply-col/", rundown_views.rd_apply_col, name="rd_apply_col"),
    path("<int:rd_id>/items/add/", rundown_views.rd_add_item, name="rd_add_item"),
    path("<int:rd_id>/items/add-doc/", rundown_views.rd_add_doc, name="rd_add_doc"),
    path("<int:rd_id>/items/save/", rundown_views.rd_save_items, name="rd_save_items"),
    path(
        "<int:rd_id>/items/quick-edit/",
        rundown_views.rd_item_quick_edit,
        name="rd_item_quick_edit",
    ),
    path(
        "<int:rd_id>/items/<int:item_id>/delete/",
        rundown_views.rd_delete_item,
        name="rd_delete_item",
    ),
    path(
        "<int:rd_id>/items/<int:item_id>/move/<str:direction>/",
        rundown_views.rd_move_item,
        name="rd_move_item",
    ),
    path("<int:rd_id>/delete/", rundown_views.rd_delete, name="rd_delete"),
    path("<int:rd_id>/print/", rundown_views.rd_print, name="rd_print"),
    path("<int:rd_id>/xlsx/", rundown_views.rd_xlsx, name="rd_xlsx"),
]
