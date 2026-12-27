"""播出串联单路由（v2）。"""

from django.urls import path

from core import rd_edit, rd_list, rd_output

urlpatterns = [
    path("", rd_list.rd_list, name="rd_list"),
    path("rules/", rd_list.rd_rules_save, name="rd_rules_save"),
    path("create/", rd_list.rd_create, name="rd_create"),
    path("pick/", rd_list.rd_pick, name="rd_pick"),
    path("options/", rd_list.rd_options, name="rd_options"),
    path("append-docs/", rd_list.rd_append_docs, name="rd_append_docs"),
    path("export/", rd_output.rd_export, name="rd_export"),
    path("<int:rd_id>/text/", rd_output.rd_text, name="rd_text"),
    path("<int:rd_id>/edit/", rd_edit.rd_edit, name="rd_edit"),
    path("<int:rd_id>/meta/", rd_edit.rd_meta, name="rd_meta"),
    path("<int:rd_id>/output-settings/", rd_edit.rd_output_settings, name="rd_output_settings"),
    path("<int:rd_id>/unlock/", rd_edit.rd_unlock, name="rd_unlock"),
    path("<int:rd_id>/lock/", rd_edit.rd_lock, name="rd_lock"),
    path("<int:rd_id>/snapshots/create/", rd_edit.rd_snapshot_create, name="rd_snapshot_create"),
    path("<int:rd_id>/apply-col/", rd_edit.rd_apply_col, name="rd_apply_col"),
    path("<int:rd_id>/items/add/", rd_edit.rd_add_item, name="rd_add_item"),
    path("<int:rd_id>/items/add-doc/", rd_edit.rd_add_doc, name="rd_add_doc"),
    path("<int:rd_id>/items/add-docs/", rd_edit.rd_add_docs, name="rd_add_docs"),
    path("<int:rd_id>/items/save/", rd_edit.rd_save_items, name="rd_save_items"),
    path(
        "<int:rd_id>/items/extra/",
        rd_edit.rd_item_extra,
        name="rd_item_extra",
    ),
    path(
        "<int:rd_id>/items/<int:item_id>/sync/",
        rd_edit.rd_sync_item,
        name="rd_sync_item",
    ),
    path(
        "<int:rd_id>/items/<int:item_id>/replay/",
        rd_edit.rd_replay_item,
        name="rd_replay_item",
    ),
    path("<int:rd_id>/items/sync-all/", rd_edit.rd_sync_all, name="rd_sync_all"),
    path(
        "<int:rd_id>/items/<int:item_id>/delete/",
        rd_edit.rd_delete_item,
        name="rd_delete_item",
    ),
    path(
        "<int:rd_id>/items/<int:item_id>/move/<str:direction>/",
        rd_edit.rd_move_item,
        name="rd_move_item",
    ),
    path("<int:rd_id>/delete/", rd_list.rd_delete, name="rd_delete"),
    path("<int:rd_id>/print/", rd_output.rd_print, name="rd_print"),
    path("<int:rd_id>/pdf/", rd_output.rd_pdf, name="rd_pdf"),
    path("<int:rd_id>/xlsx/", rd_output.rd_xlsx, name="rd_xlsx"),
]
