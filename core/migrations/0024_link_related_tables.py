"""P3 第一阶段：把关联表中的裸整数引用改为真实 ForeignKey 约束。

只登记模型状态并做 DB 约束补齐，不重建/丢弃既有列：
- doc_revisions.doc_id/editor_id、doc_clean_log.doc_id、doc_pool_log.user_id、
  rundown.creator_id、rundown_item.rundown_id/doc_id、api_token.created_by、
  api_token_audit.token_id/actor_id 统一加外键；
- doc_tags.tags_id 重命名为 tag_id；
- 清理历史孤儿修订/审计记录，并把指向 0/不存在用户/不存在稿件的引用置空。
"""

from __future__ import annotations

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

FK_DEFS = (
    ("doc_revisions", "fk_rev_doc", "doc_id", "doc", "CASCADE"),
    ("doc_revisions", "fk_rev_editor", "editor_id", "users", "SET NULL"),
    ("doc_clean_log", "fk_clean_doc", "doc_id", "doc", "SET NULL"),
    ("doc_pool_log", "fk_pool_user", "user_id", "users", "SET NULL"),
    ("rundown", "fk_rundown_creator", "creator_id", "users", "SET NULL"),
    ("rundown_item", "fk_ri_rundown", "rundown_id", "rundown", "CASCADE"),
    ("rundown_item", "fk_ri_doc", "doc_id", "doc", "SET NULL"),
    ("api_token", "fk_token_creator", "created_by", "users", "SET NULL"),
    ("api_token_audit", "fk_audit_token", "token_id", "api_token", "CASCADE"),
    ("api_token_audit", "fk_audit_actor", "actor_id", "users", "SET NULL"),
)


def _add_fk(cur, table: str, name: str, column: str, target: str, on_delete: str) -> None:
    cur.execute(
        "SELECT 1 FROM pg_constraint WHERE conname=%s AND conrelid=%s::regclass",
        [name, table],
    )
    if cur.fetchone():
        return
    cur.execute(
        'ALTER TABLE "%s" ADD CONSTRAINT "%s" FOREIGN KEY ("%s") '
        'REFERENCES "%s"("id") ON DELETE %s'
        % (table, name, column, target, on_delete)
    )


def link_related(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        # 清理无法归属的修订/审计记录与悬空引用
        cur.execute(
            "DELETE FROM doc_revisions r WHERE NOT EXISTS "
            "(SELECT 1 FROM doc d WHERE d.id = r.doc_id)"
        )
        cur.execute("ALTER TABLE doc_revisions ALTER COLUMN editor_id DROP NOT NULL")
        cur.execute(
            "UPDATE doc_revisions SET editor_id = NULL "
            "WHERE editor_id IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM users u WHERE u.id = doc_revisions.editor_id)"
        )
        cur.execute("ALTER TABLE doc_clean_log ALTER COLUMN doc_id DROP NOT NULL")
        cur.execute(
            "UPDATE doc_clean_log SET doc_id = NULL "
            "WHERE doc_id IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM doc d WHERE d.id = doc_clean_log.doc_id)"
        )
        cur.execute("ALTER TABLE doc_pool_log ALTER COLUMN user_id DROP NOT NULL")
        cur.execute(
            "UPDATE doc_pool_log SET user_id = NULL "
            "WHERE user_id IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM users u WHERE u.id = doc_pool_log.user_id)"
        )
        cur.execute("ALTER TABLE rundown ALTER COLUMN creator_id DROP NOT NULL")
        cur.execute(
            "UPDATE rundown SET creator_id = NULL "
            "WHERE creator_id IS NULL OR creator_id = 0 OR NOT EXISTS "
            "(SELECT 1 FROM users u WHERE u.id = rundown.creator_id)"
        )
        cur.execute(
            "UPDATE rundown_item SET doc_id = NULL "
            "WHERE doc_id IS NOT NULL AND (doc_id <= 0 OR NOT EXISTS "
            "(SELECT 1 FROM doc d WHERE d.id = rundown_item.doc_id))"
        )
        cur.execute(
            "UPDATE api_token SET created_by = NULL "
            "WHERE created_by IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM users u WHERE u.id = api_token.created_by)"
        )
        cur.execute(
            "DELETE FROM api_token_audit a WHERE NOT EXISTS "
            "(SELECT 1 FROM api_token t WHERE t.id = a.token_id)"
        )
        cur.execute(
            "UPDATE api_token_audit SET actor_id = NULL "
            "WHERE actor_id IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM users u WHERE u.id = api_token_audit.actor_id)"
        )
        cur.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name='doc_tags' "
            "AND column_name='tags_id'"
        )
        if cur.fetchone():
            cur.execute("ALTER TABLE doc_tags RENAME COLUMN tags_id TO tag_id")
        for table, name, column, target, on_delete in FK_DEFS:
            _add_fk(cur, table, name, column, target, on_delete)


def unlink_related(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        for table, name, _column, _target, _on_delete in FK_DEFS:
            cur.execute('ALTER TABLE "%s" DROP CONSTRAINT IF EXISTS "%s"' % (table, name))
        cur.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name='doc_tags' "
            "AND column_name='tag_id'"
        )
        if cur.fetchone():
            cur.execute("ALTER TABLE doc_tags RENAME COLUMN tag_id TO tags_id")
        # 修正旧模型要求非空的列，避免回滚后被 NOT NULL 阻挡
        cur.execute("UPDATE doc_revisions SET editor_id = 0 WHERE editor_id IS NULL")
        cur.execute("ALTER TABLE doc_revisions ALTER COLUMN editor_id SET NOT NULL")
        cur.execute("UPDATE doc_clean_log SET doc_id = 0 WHERE doc_id IS NULL")
        cur.execute("ALTER TABLE doc_clean_log ALTER COLUMN doc_id SET NOT NULL")
        cur.execute("UPDATE doc_pool_log SET user_id = 0 WHERE user_id IS NULL")
        cur.execute("ALTER TABLE doc_pool_log ALTER COLUMN user_id SET NOT NULL")
        cur.execute("UPDATE rundown SET creator_id = 0 WHERE creator_id IS NULL")
        cur.execute("ALTER TABLE rundown ALTER COLUMN creator_id SET NOT NULL")


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0023_native_auth_user"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(link_related, unlink_related),
            ],
            state_operations=[
                migrations.AlterModelOptions(
                    name="docrevision",
                    options={"managed": True, "ordering": ["doc", "-ver"]},
                ),
                migrations.RemoveConstraint(
                    model_name="docrevision",
                    name="uniq_doc_revision_ver",
                ),
                migrations.RemoveIndex(
                    model_name="doccleanlog",
                    name="idx_clean_log_doc",
                ),
                migrations.RemoveIndex(
                    model_name="docrevision",
                    name="FK_rev_doc",
                ),
                migrations.RemoveIndex(
                    model_name="rundownitem",
                    name="idx_ri_rundown",
                ),
                migrations.RemoveField(
                    model_name="apitokenaudit",
                    name="actor_id",
                ),
                migrations.RemoveField(
                    model_name="apitokenaudit",
                    name="token_id",
                ),
                migrations.RemoveField(
                    model_name="doccleanlog",
                    name="doc_id",
                ),
                migrations.RemoveField(
                    model_name="docpoollog",
                    name="user_id",
                ),
                migrations.RemoveField(
                    model_name="docrevision",
                    name="doc_id",
                ),
                migrations.RemoveField(
                    model_name="docrevision",
                    name="editor_id",
                ),
                migrations.RemoveField(
                    model_name="rundown",
                    name="creator_id",
                ),
                migrations.RemoveField(
                    model_name="rundownitem",
                    name="doc_id",
                ),
                migrations.RemoveField(
                    model_name="rundownitem",
                    name="rundown_id",
                ),
                migrations.AddField(
                    model_name="apitokenaudit",
                    name="actor",
                    field=models.ForeignKey(
                        blank=True,
                        db_column="actor_id",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                migrations.AddField(
                    model_name="apitokenaudit",
                    name="token",
                    field=models.ForeignKey(
                        db_column="token_id",
                        default=None,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="core.apitoken",
                    ),
                    preserve_default=False,
                ),
                migrations.AddField(
                    model_name="doccleanlog",
                    name="doc",
                    field=models.ForeignKey(
                        blank=True,
                        db_column="doc_id",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="core.doc",
                    ),
                ),
                migrations.AddField(
                    model_name="docpoollog",
                    name="user",
                    field=models.ForeignKey(
                        blank=True,
                        db_column="user_id",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                migrations.AddField(
                    model_name="docrevision",
                    name="doc",
                    field=models.ForeignKey(
                        db_column="doc_id",
                        default=None,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="core.doc",
                    ),
                    preserve_default=False,
                ),
                migrations.AddField(
                    model_name="docrevision",
                    name="editor",
                    field=models.ForeignKey(
                        blank=True,
                        db_column="editor_id",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                migrations.AddField(
                    model_name="rundown",
                    name="creator",
                    field=models.ForeignKey(
                        blank=True,
                        db_column="creator_id",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                migrations.AddField(
                    model_name="rundownitem",
                    name="doc",
                    field=models.ForeignKey(
                        blank=True,
                        db_column="doc_id",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="core.doc",
                    ),
                ),
                migrations.AddField(
                    model_name="rundownitem",
                    name="rundown",
                    field=models.ForeignKey(
                        db_column="rundown_id",
                        default=None,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="core.rundown",
                    ),
                    preserve_default=False,
                ),
                migrations.AlterField(
                    model_name="apitoken",
                    name="created_by",
                    field=models.ForeignKey(
                        blank=True,
                        db_column="created_by",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                migrations.AlterField(
                    model_name="doctag",
                    name="tag",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="core.tag",
                    ),
                ),
                migrations.AddIndex(
                    model_name="doccleanlog",
                    index=models.Index(fields=["doc"], name="idx_clean_log_doc"),
                ),
                migrations.AddIndex(
                    model_name="docrevision",
                    index=models.Index(fields=["doc"], name="FK_rev_doc"),
                ),
                migrations.AddIndex(
                    model_name="rundownitem",
                    index=models.Index(fields=["rundown"], name="idx_ri_rundown"),
                ),
                migrations.AddConstraint(
                    model_name="docrevision",
                    constraint=models.UniqueConstraint(
                        fields=("doc", "ver"), name="uniq_doc_revision_ver"
                    ),
                ),
            ],
        ),
    ]
