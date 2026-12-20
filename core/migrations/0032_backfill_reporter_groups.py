"""取消零分身份组隐式回退前，先为未分组账号显式补上 reporter 组。

此前 `rbac.group_key_for()` 在账号没有任何 `auth_user_groups` 记录时
隐式回退为内置 reporter；取消该兜底后零组账号将没有任何权限。
本迁移与 `manage.py usergroup_audit --commit` 保持同一口径：
把当前没有任何身份组的账号补充为 reporter 组，避免升级后失去基础权限。
"""

from django.db import migrations


def backfill_reporter_groups(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("core", "OAUser")
    reporter, _created = Group.objects.get_or_create(name="reporter")
    users = User.objects.filter(groups__isnull=True).distinct()
    for user in users:
        user.groups.add(reporter)


def noop_reverse(apps, schema_editor):
    """回滚保持数据不变：无法区分原有 reporter 与本次回填。"""


class Migration(migrations.Migration):

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("core", "0031_review_manage_permission"),
    ]

    operations = [
        migrations.RunPython(backfill_reporter_groups, noop_reverse),
    ]
