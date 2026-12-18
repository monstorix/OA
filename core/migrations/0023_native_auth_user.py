"""P2 原生认证：OAUser -> Django 自定义用户模型 + auth 权限表。

- 将 `oauser` 重命名为 `users`，字段改为 Django `AbstractBaseUser` 标准结构；
- 旧密保字段改名 `security_question` / `security_answer`；
- 旧口令串转换为 Django hasher 可识别的带前缀格式（新口令由 PBKDF2 生成）；
- 将 `site_settings` 中的 `rbac_*` 配置一次性迁入 `auth_group` /
  `auth_permission` / `auth_user_groups`，自定义组显示名写入 `role_profiles`；
- 空库（测试/新部署）会由本迁移创建默认 3 个身份组与 29 个权限行。
"""

from __future__ import annotations

import hashlib
import re

import core.fields
import core.models
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

_MD5_RE = re.compile(r"^[0-9a-fA-F]{32}$")


def prepare_users(apps, schema_editor):
    """重命名前清洗用户名并把历史口令转为带算法前缀的格式。"""
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        cur.execute("SELECT id, username, password FROM oauser ORDER BY id")
        rows = cur.fetchall()
        seen: set[str] = set()
        updates = []
        for uid, username, password in rows:
            name = (username or "").strip()
            if not name:
                raise RuntimeError("用户 %s 的用户名为空，无法迁移为 Django 用户" % uid)
            key = name.lower()
            if key in seen:
                raise RuntimeError("存在重名用户（忽略大小写）：%s" % name)
            seen.add(key)
            stored = password or ""
            if not stored:
                converted = "!unusable"
            elif stored.startswith(("bcrypt_2a$", "legacy_md5$", "pbkdf2_")):
                converted = stored
            elif stored.startswith(("$2a$", "$2b$")):
                converted = "bcrypt_2a$" + stored
            elif _MD5_RE.match(stored):
                converted = "legacy_md5$" + stored.upper()
            else:
                raise RuntimeError("用户 %s 的口令格式无法识别，已中止迁移" % uid)
            if len(converted) > 128:
                raise RuntimeError("用户 %s 的口令哈希超过 128 字符" % uid)
            if name != username or converted != password:
                updates.append((name, converted, uid))
        for name, converted, uid in updates:
            cur.execute(
                "UPDATE oauser SET username=%s, password=%s WHERE id=%s",
                [name, converted, uid],
            )


def restore_passwords(apps, schema_editor):
    """回滚时去掉兼容前缀（升级后的 PBKDF2 保持原样）。"""
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    table = apps.get_model("core", "OAUser")._meta.db_table
    with connection.cursor() as cur:
        cur.execute("SELECT id, password FROM %s" % table)
        for uid, stored in cur.fetchall():
            value = stored or ""
            if value.startswith("bcrypt_2a$"):
                value = value[len("bcrypt_2a$"):]
            elif value.startswith("legacy_md5$"):
                value = value[len("legacy_md5$"):]
            else:
                continue
            cur.execute(
                "UPDATE %s SET password=%%s WHERE id=%%s" % table, [value, uid]
            )


def migrate_rbac(apps, schema_editor):
    """把旧 site_settings 的 RBAC 配置迁入 Django auth 权限表。"""
    from core import permissions as perms_cat

    SiteSetting = apps.get_model("core", "SiteSetting")
    settings = {
        row.setting_key: row.setting_value or ""
        for row in SiteSetting.objects.filter(setting_key__startswith="rbac_")
    }

    groups = {
        key: {
            "label": spec["label"],
            "perms": set(spec["perms"]),
            "builtin": True,
        }
        for key, spec in perms_cat.DEFAULT_GROUPS.items()
    }
    users: dict[str, str] = {}
    for key, value in settings.items():
        if key.startswith("rbac_group_"):
            group_key = key[len("rbac_group_"):]
            label, _, mask = value.partition("|")
            groups[group_key] = {
                "label": label or group_key,
                "perms": perms_cat.decode_mask(mask),
                "builtin": group_key in perms_cat.DEFAULT_GROUPS,
            }
        elif key.startswith("rbac_user_"):
            uid = key[len("rbac_user_"):]
            if value.strip():
                users[uid] = value.strip()

    try:
        stored_version = int((settings.get("rbac_version") or "0").strip() or 0)
    except ValueError:
        stored_version = 0
    for version in range(stored_version + 1, perms_cat.CATALOG_VERSION + 1):
        for group_key, extra in (perms_cat.UPGRADE_GRANTS.get(version) or {}).items():
            spec = groups.get(group_key)
            if spec is not None:
                spec["perms"] |= set(extra)

    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("core", "OAUser")
    RoleProfile = apps.get_model("core", "RoleProfile")

    ct, _created = ContentType.objects.get_or_create(
        app_label="core", model="rbac"
    )
    permission_rows = {}
    for key, label, _group in perms_cat.CATALOG:
        perm, _created = Permission.objects.get_or_create(
            content_type=ct,
            codename=key,
            defaults={"name": label},
        )
        permission_rows[key] = perm

    group_rows = {}
    for key, spec in groups.items():
        group, _created = Group.objects.update_or_create(name=key)
        group.permissions.set([
            permission_rows[perm]
            for perm in spec["perms"]
            if perm in permission_rows
        ])
        RoleProfile.objects.update_or_create(
            group=group, defaults={"label": (spec["label"] or key)[:60]}
        )
        group_rows[key] = group

    for uid, group_key in users.items():
        target_group = group_rows.get(group_key)
        user = User.objects.filter(pk=uid).first()
        if user is not None and target_group is not None:
            user.groups.set([target_group])

    # 旧配置已完整落库到 auth_* 表，删除 site_settings 中的遗留键。
    SiteSetting.objects.filter(setting_key__startswith="rbac_").delete()


def restore_rbac(apps, schema_editor):
    """回滚：把 auth_* 权限表状态写回 site_settings 键值。"""
    from core import permissions as perms_cat

    SiteSetting = apps.get_model("core", "SiteSetting")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("core", "OAUser")
    RoleProfile = apps.get_model("core", "RoleProfile")

    profiles = {row.group_id: row.label for row in RoleProfile.objects.all()}
    for group in Group.objects.all().order_by("name"):
        perms = {
            p.codename for p in group.permissions.all()
            if p.codename in perms_cat.ALL_PERMS
        }
        label = profiles.get(group.id) or group.name
        value = "%s|%s" % (label[:60], perms_cat.encode_mask(perms))
        SiteSetting.objects.update_or_create(
            setting_key="rbac_group_" + group.name,
            defaults={"setting_value": value[:255]},
        )
    for user in User.objects.prefetch_related("groups").order_by("id"):
        groups = list(user.groups.all())
        if groups:
            SiteSetting.objects.update_or_create(
                setting_key="rbac_user_%s" % user.pk,
                defaults={"setting_value": groups[0].name[:36]},
            )
    SiteSetting.objects.update_or_create(
        setting_key="rbac_version",
        defaults={"setting_value": str(perms_cat.CATALOG_VERSION)},
    )


class Migration(migrations.Migration):

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("core", "0022_reconcile_legacy_schema"),
    ]

    operations = [
        migrations.RunPython(prepare_users, restore_passwords),
        migrations.AlterModelTable(
            name="oauser",
            table="users",
        ),
        migrations.AlterModelManagers(
            name="oauser",
            managers=[
                ("objects", core.models.OAUserManager()),
            ],
        ),
        migrations.RenameField(
            model_name="oauser",
            old_name="sec_a",
            new_name="security_answer",
        ),
        migrations.RenameField(
            model_name="oauser",
            old_name="sec_q",
            new_name="security_question",
        ),
        migrations.AddField(
            model_name="oauser",
            name="date_joined",
            field=core.fields.NaiveDateTimeField(default=django.utils.timezone.now),
        ),
        migrations.AddField(
            model_name="oauser",
            name="email",
            field=models.EmailField(blank=True, default="", max_length=254),
        ),
        migrations.AddField(
            model_name="oauser",
            name="groups",
            field=models.ManyToManyField(
                blank=True,
                help_text="The groups this user belongs to. A user will get all permissions granted to each of their groups.",
                related_name="user_set",
                related_query_name="user",
                to="auth.group",
                verbose_name="groups",
            ),
        ),
        migrations.AddField(
            model_name="oauser",
            name="is_active",
            field=models.BooleanField(db_default=True, default=True),
        ),
        migrations.AddField(
            model_name="oauser",
            name="is_staff",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name="oauser",
            name="is_superuser",
            field=models.BooleanField(
                default=False,
                help_text="Designates that this user has all permissions without explicitly assigning them.",
                verbose_name="superuser status",
            ),
        ),
        migrations.AddField(
            model_name="oauser",
            name="last_login",
            field=core.fields.NaiveDateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="oauser",
            name="user_permissions",
            field=models.ManyToManyField(
                blank=True,
                help_text="Specific permissions for this user.",
                related_name="user_set",
                related_query_name="user",
                to="auth.permission",
                verbose_name="user permissions",
            ),
        ),
        migrations.AlterField(
            model_name="oauser",
            name="password",
            field=models.CharField(default=None, max_length=128, verbose_name="password"),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="oauser",
            name="username",
            field=models.CharField(
                db_collation="oa_ci", default=None, max_length=20, unique=True
            ),
            preserve_default=False,
        ),
        migrations.CreateModel(
            name="RoleProfile",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("label", models.CharField(max_length=60)),
                (
                    "group",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="role_profile",
                        to="auth.group",
                    ),
                ),
            ],
            options={
                "db_table": "role_profiles",
                "managed": True,
            },
        ),
        migrations.RunPython(migrate_rbac, restore_rbac),
    ]
