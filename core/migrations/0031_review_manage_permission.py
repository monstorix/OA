"""新增审核流程配置权限 `review.manage`。

审核流程配置原先复用 `roles.manage`；拆分后：
- 全新库由 0023 按默认组写入（admin 全权、editor 不含 EDITOR_ONLY）；
- 已有库在本迁移里补建 Permission，并授予原先拥有 `roles.manage` 的
  所有身份组（含自定义组）与内置 admin，避免升级后失去配置入口。
"""

from django.db import migrations


def grant_review_manage(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")

    ct, _created = ContentType.objects.get_or_create(
        app_label="core", model="rbac"
    )
    perm, _created = Permission.objects.get_or_create(
        content_type=ct,
        codename="review.manage",
        defaults={"name": "审核流程配置"},
    )
    roles_perm = Permission.objects.filter(
        content_type=ct, codename="roles.manage"
    ).first()
    group_ids = set()
    if roles_perm is not None:
        group_ids |= set(
            Group.objects.filter(permissions=roles_perm).values_list("id", flat=True)
        )
    group_ids |= set(
        Group.objects.filter(name="admin").values_list("id", flat=True)
    )
    for group in Group.objects.filter(id__in=group_ids):
        group.permissions.add(perm)


def revoke_review_manage(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    ct = ContentType.objects.filter(app_label="core", model="rbac").first()
    if ct is not None:
        Permission.objects.filter(
            content_type=ct, codename="review.manage"
        ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("core", "0030_review_workflow"),
    ]

    operations = [
        migrations.RunPython(grant_review_manage, revoke_review_manage),
    ]
