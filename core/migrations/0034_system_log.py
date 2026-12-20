"""新增系统操作日志表，并把存量存储池台账与 API 令牌审计摘要回填进来。

- 新表 `system_log` 为只写不改的跨模块操作摘要；
- `DocPoolLog` → `pool.archive / pool.restore / pool.include`；
- `ApiTokenAudit` → `api.create / api.update / api.rotate / api.revoke`（不含令牌明文）；
- 回填与新建表同迁移，reverse 留空（日志表随 CreateModel 反向删除）。
"""

import core.fields
from django.conf import settings
from django.db import migrations, models


def _clip(value, size):
    return (value or "")[:size]


def _flush(model, rows):
    if rows:
        model.objects.bulk_create(rows, batch_size=500)
        rows.clear()


def backfill_system_log(apps, schema_editor):
    SystemLog = apps.get_model("core", "SystemLog")
    DocPoolLog = apps.get_model("core", "DocPoolLog")
    ApiTokenAudit = apps.get_model("core", "ApiTokenAudit")
    ApiToken = apps.get_model("core", "ApiToken")
    db = schema_editor.connection.alias

    pool_labels = {
        "archive": "移入冷备",
        "restore": "移回热区",
        "include": "查询开关",
    }
    rows = []
    for row in DocPoolLog.objects.using(db).order_by("id").iterator():
        if row.action == "include":
            summary = row.cond_text or "调整查询开关"
        else:
            label = pool_labels.get(row.action, row.action)
            cond = (row.cond_text or "").strip()
            summary = ("%s %d 篇：%s" % (label, int(row.doc_count or 0), cond)).rstrip("：")
        reporter_ids = [
            int(part.strip())
            for part in (row.reporter_ids or "").split(",")
            if part.strip().isdigit()
        ]
        rows.append(SystemLog(
            created_at=row.created_at,
            actor_id=row.user_id,
            actor_name=_clip(row.user_name, 64),
            category="pool",
            action="pool." + _clip(row.action, 16),
            summary=_clip(summary, 255),
            target_type="pool",
            target_label=_clip(row.cond_text, 128),
            detail={
                "mode": row.mode or "",
                "doc_count": int(row.doc_count or 0),
                "reporter_ids": reporter_ids,
                "date_from": row.date_from.isoformat() if row.date_from else None,
                "date_to": row.date_to.isoformat() if row.date_to else None,
                "cond_text": row.cond_text or "",
            },
        ))
        if len(rows) >= 500:
            _flush(SystemLog, rows)
    _flush(SystemLog, rows)

    token_names = dict(
        ApiToken.objects.using(db).values_list("id", "name")
    )
    api_labels = {
        "create": "签发",
        "update": "编辑",
        "rotate": "轮换明文",
        "revoke": "吊销",
    }
    rows = []
    for row in ApiTokenAudit.objects.using(db).order_by("id").iterator():
        before = row.before_json or {}
        after = row.after_json or {}
        name = (
            after.get("name")
            or before.get("name")
            or token_names.get(row.token_id)
            or "#%d" % row.token_id
        )
        label = api_labels.get(row.action, row.action)
        rows.append(SystemLog(
            created_at=row.created_at,
            actor_id=row.actor_id,
            actor_name=_clip(row.actor_name, 64),
            category="api",
            action="api." + _clip(row.action, 20),
            summary=_clip("%s API 令牌「%s」" % (label, name), 255),
            target_type="api_token",
            target_id=row.token_id,
            target_label=_clip(name, 128),
            detail={
                "audit_action": row.action or "",
                "before": before,
                "after": after,
            },
        ))
        if len(rows) >= 500:
            _flush(SystemLog, rows)
    _flush(SystemLog, rows)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0033_retire_compat_permissions"),
    ]

    operations = [
        migrations.CreateModel(
            name="SystemLog",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("created_at", core.fields.NaiveDateTimeField()),
                ("actor_name", models.CharField(default="", max_length=64)),
                ("category", models.CharField(max_length=24)),
                ("action", models.CharField(max_length=32)),
                ("summary", models.CharField(default="", max_length=255)),
                ("target_type", models.CharField(default="", max_length=32)),
                ("target_id", models.BigIntegerField(blank=True, null=True)),
                ("target_label", models.CharField(default="", max_length=128)),
                ("detail", models.JSONField(blank=True, default=dict)),
                ("actor", models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=models.deletion.SET_NULL,
                    related_name="+",
                    to=settings.AUTH_USER_MODEL,
                    db_column="actor_id",
                )),
            ],
            options={
                "db_table": "system_log",
                "ordering": ["-id"],
                "managed": True,
                "indexes": [
                    models.Index(fields=["created_at"], name="idx_system_log_time"),
                    models.Index(fields=["category", "-id"], name="idx_system_log_cat"),
                ],
            },
        ),
        migrations.RunPython(backfill_system_log, migrations.RunPython.noop),
    ]
