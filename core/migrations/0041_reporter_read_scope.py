"""内置记者组默认获得可阅读他稿范围。

背景：为「只读账号」接通只读查看后，记者等原本只能看本人稿件的账号也需要在
扩展/检索等场景阅读其他稿件，避免反复切换编辑账号；稿件库默认视图仍只显示
本人稿件（由列表范围筛选器切换），因此这里是可阅读范围权限，不是列表默认。

- 全新库由 0023 按 DEFAULT_GROUPS 写入，已含这两项权限；
- 已有库在本迁移中补授给内置 reporter 组，管理员可随后在权限页调整。
"""

from django.db import migrations


def grant_reporter_read_scope(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")

    group = Group.objects.filter(name="reporter").first()
    if group is None:
        return
    ct, _created = ContentType.objects.get_or_create(
        app_label="core", model="rbac"
    )
    for codename, label in (
        ("search.scope.group", "可阅读本组同事的稿件（检索/扩展/计分等）"),
        ("search.scope.all", "可阅读全部稿件（检索/扩展/计分等）"),
    ):
        perm, _created = Permission.objects.get_or_create(
            content_type=ct, codename=codename, defaults={"name": label}
        )
        group.permissions.add(perm)


def revoke_reporter_read_scope(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")

    group = Group.objects.filter(name="reporter").first()
    if group is None:
        return
    ct = ContentType.objects.filter(app_label="core", model="rbac").first()
    if ct is None:
        return
    perms = list(Permission.objects.filter(
        content_type=ct,
        codename__in=("search.scope.group", "search.scope.all"),
    ))
    if perms:
        group.permissions.remove(*perms)


class Migration(migrations.Migration):

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("core", "0040_oauth2"),
    ]

    operations = [
        migrations.RunPython(grant_reporter_read_scope, revoke_reporter_read_scope),
    ]
