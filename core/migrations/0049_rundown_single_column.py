from django.db import migrations, models
import django.db.models.deletion


def backfill_column_and_drop_item_columns(apps, schema_editor):
    """整单单栏目收口：补全 Rundown.column，丢弃条目级多栏目关联。

    旧数据由 0048 回填过 default_column（现改名 column）；这里兜底处理
    colname 存在但外键为空、或仅条目关联有栏目的历史行。
    """
    Rundown = apps.get_model("core", "Rundown")
    RundownCol = apps.get_model("core", "RundownCol")
    RundownItem = apps.get_model("core", "RundownItem")
    RundownItemColumn = apps.get_model("core", "RundownItemColumn")
    Tag = apps.get_model("core", "Tag")

    cache = {c.name: c for c in RundownCol.objects.all()}

    def get_col(name):
        clean = (name or "").strip()[:50]
        if not clean:
            return None
        col = cache.get(clean)
        if col is None:
            col = RundownCol.objects.create(name=clean, enabled=True)
            if not Tag.objects.filter(name=clean, kind=4).exists():
                Tag.objects.create(name=clean, kind=4)
            cache[clean] = col
        return col

    for rd in Rundown.objects.filter(column__isnull=True):
        name = (rd.colname or "").strip()
        if not name:
            link = (
                RundownItemColumn.objects.filter(
                    item__rundown_id=rd.id, is_primary=True
                )
                .select_related("column")
                .order_by("sortno", "id")
                .first()
            )
            if link is not None and link.column is not None:
                name = link.column.name
        col = get_col(name)
        if col is not None:
            rd.column_id = col.id
            rd.colname = col.name
            rd.save(update_fields=["column", "colname"])

    # 条目旧字符串镜像统一跟随节目单唯一栏目（不改动已匹配项）
    for rd in Rundown.objects.exclude(column__isnull=True):
        col_name = rd.column.name
        if rd.colname != col_name:
            rd.colname = col_name
            rd.save(update_fields=["colname"])
        RundownItem.objects.filter(rundown_id=rd.id).exclude(
            colname=col_name
        ).update(colname=col_name)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0048_rundown_item_columns"),
    ]

    operations = [
        migrations.RenameField(
            model_name="rundown",
            old_name="default_column",
            new_name="column",
        ),
        migrations.AlterField(
            model_name="rundown",
            name="column",
            field=models.ForeignKey(
                blank=True,
                db_column="column_id",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="core.rundowncol",
            ),
        ),
        migrations.RunPython(
            backfill_column_and_drop_item_columns,
            migrations.RunPython.noop,
        ),
        migrations.DeleteModel(
            name="RundownItemColumn",
        ),
    ]
