"""迁移退役兼容权限键并补齐串联单「写含读」。

- `docform.meta` → 有该键的组补授 `docform.use`，随后删除旧授权与 Permission 行；
- `tags.attach` → 有该键的组补授 `docs.tag`，随后删除旧授权与 Permission 行；
- 有 `rundown.edit` 的组补授 `rundown.use`，保证模板/后端统一按 rundown.use 查看。

全新库由 0023 按当前 DEFAULT_GROUPS 写入，不含退役键；本迁移同时兼容已有库。
"""

from django.db import migrations


def retire_permissions(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")

    ct, _created = ContentType.objects.get_or_create(
        app_label="core", model="rbac"
    )

    def perm(key, name):
        row, _created = Permission.objects.get_or_create(
            content_type=ct, codename=key, defaults={"name": name}
        )
        return row

    docform_use = perm("docform.use", "审播单：拣选/打印/导出")
    docform_meta = Permission.objects.filter(
        content_type=ct, codename="docform.meta"
    ).first()
    docs_tag = perm("docs.tag", "批量挂接标签")
    tags_attach = Permission.objects.filter(
        content_type=ct, codename="tags.attach"
    ).first()
    rundown_use = perm("rundown.use", "串联单：查看/打印/导出")
    rundown_edit = Permission.objects.filter(
        content_type=ct, codename="rundown.edit"
    ).first()

    if docform_meta is not None:
        for group in Group.objects.filter(permissions=docform_meta):
            group.permissions.add(docform_use)
            group.permissions.remove(docform_meta)
    if tags_attach is not None:
        for group in Group.objects.filter(permissions=tags_attach):
            group.permissions.add(docs_tag)
            group.permissions.remove(tags_attach)
    if rundown_edit is not None:
        for group in Group.objects.filter(permissions=rundown_edit):
            group.permissions.add(rundown_use)

    Permission.objects.filter(
        content_type=ct, codename__in=["docform.meta", "tags.attach"]
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("core", "0032_backfill_reporter_groups"),
    ]

    operations = [
        migrations.RunPython(retire_permissions, migrations.RunPython.noop),
    ]
