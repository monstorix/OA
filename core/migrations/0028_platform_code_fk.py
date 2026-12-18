"""P3 最终收敛：平台身份单轨化（移除 legacy_type，Doc.platform 指向 Platform.code）。

- 稿件平台迁移：旧整数 type 按 platforms.legacy_type 映射为平台编码，写入新列
  ``platform_id``，空值/未知值归入标准平台；随后收紧为非空并建立外键
  ``fk_doc_platform -> platforms(code)``；
- API 令牌 ``data_scope.docs.types`` 中的历史整数同步转换为平台编码；
- 删除旧列 ``doc.type`` 与 ``platforms.legacy_type``；
- 反向迁移重建 ``legacy_type``（standard=0、newmedia=1、其余按排序递增）与整数列。
"""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


def _columns(cur, table: str) -> set[str]:
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s",
        [table],
    )
    return {row[0] for row in cur.fetchall()}


def _scope_with_codes(data, legacy_map: dict[int, str], codes: set[str]):
    """把 data_scope.docs.types 里的历史整数转换成平台编码。"""
    if not isinstance(data, dict):
        return data, False
    docs = data.get("docs")
    if not isinstance(docs, dict) or "types" not in docs:
        return data, False
    old = docs.get("types") or []
    if not isinstance(old, list):
        return data, False
    converted: list[str] = []
    for raw in old:
        code = None
        if isinstance(raw, bool):
            code = None
        elif isinstance(raw, int):
            code = legacy_map.get(raw)
        else:
            text = str(raw or "").strip()
            if text.isdigit():
                code = legacy_map.get(int(text))
            elif text in codes:
                code = text
        if code in codes and code not in converted:
            converted.append(code)
    if converted != old:
        docs["types"] = converted
        return data, True
    return data, False


def _migrate_tokens(apps, legacy_map: dict[int, str], codes: set[str]) -> None:
    ApiToken = apps.get_model("core", "ApiToken")
    for token in ApiToken.objects.all().iterator():
        data, changed = _scope_with_codes(token.data_scope, legacy_map, codes)
        if changed:
            ApiToken.objects.filter(pk=token.pk).update(data_scope=data)
    ApiTokenAudit = apps.get_model("core", "ApiTokenAudit")
    for audit in ApiTokenAudit.objects.all().iterator():
        before, changed_before = _scope_with_codes(
            audit.before_json, legacy_map, codes)
        after, changed_after = _scope_with_codes(
            audit.after_json, legacy_map, codes)
        if changed_before or changed_after:
            ApiTokenAudit.objects.filter(pk=audit.pk).update(
                before_json=before, after_json=after,
            )


def _ensure_default_platform(cur) -> str:
    cur.execute('SELECT "code", "is_default" FROM "platforms" ORDER BY "sortno", "code"')
    rows = cur.fetchall()
    codes = {str(row[0]) for row in rows}
    if "standard" not in codes:
        cur.execute(
            'INSERT INTO "platforms" ("code","name","color","icon","sortno",'
            '"enabled","is_default","doctype_label","scorable") '
            "VALUES ('standard','标准','#D6EAF8','bi-tv',0,true,false,'标准稿件',true) "
            'ON CONFLICT ("code") DO NOTHING'
        )
        codes.add("standard")
    if not rows:
        return "standard"
    if "standard" in codes:
        return "standard"
    default_codes = [str(row[0]) for row in rows if row[1]]
    return default_codes[0] if default_codes else str(rows[0][0])


def converge_platforms(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        default_code = _ensure_default_platform(cur)
        platform_cols = _columns(cur, "platforms")
        legacy_map: dict[int, str] = {}
        if "legacy_type" in platform_cols:
            cur.execute('SELECT "legacy_type", "code" FROM "platforms"')
            legacy_map = {int(row[0]): str(row[1]) for row in cur.fetchall()}
        cur.execute('SELECT "code" FROM "platforms"')
        codes = {str(row[0]) for row in cur.fetchall()}

        _migrate_tokens(apps, legacy_map, codes)

        doc_cols = _columns(cur, "doc")
        cur.execute(
            'ALTER TABLE "doc" ADD COLUMN IF NOT EXISTS "platform_id" varchar(32)'
        )
        if "type" in doc_cols and legacy_map:
            cur.execute(
                'UPDATE "doc" d SET "platform_id" = p."code" '
                'FROM "platforms" p WHERE p."legacy_type" = d."type" '
                'AND d."platform_id" IS NULL'
            )
        cur.execute(
            'UPDATE "doc" SET "platform_id" = %s WHERE "platform_id" IS NULL '
            'OR NOT EXISTS (SELECT 1 FROM "platforms" p '
            'WHERE p."code" = "doc"."platform_id")',
            [default_code],
        )
        cur.execute('ALTER TABLE "doc" DROP CONSTRAINT IF EXISTS "fk_doc_platform"')
        cur.execute('DROP INDEX IF EXISTS "idx_doc_type_data"')
        if "type" in doc_cols:
            cur.execute('ALTER TABLE "doc" DROP COLUMN "type" CASCADE')
        cur.execute('ALTER TABLE "doc" ALTER COLUMN "platform_id" SET NOT NULL')
        cur.execute(
            'ALTER TABLE "doc" ALTER COLUMN "platform_id" SET DEFAULT %s',
            [default_code],
        )
        cur.execute(
            'ALTER TABLE "doc" ADD CONSTRAINT "fk_doc_platform" '
            'FOREIGN KEY ("platform_id") REFERENCES "platforms"("code")'
        )
        if "legacy_type" in platform_cols:
            cur.execute('ALTER TABLE "platforms" DROP COLUMN "legacy_type" CASCADE')
        cur.execute(
            'CREATE INDEX IF NOT EXISTS "idx_doc_platform_data" '
            'ON "doc" ("platform_id", "DocData")'
        )


def _scope_with_legacy(data, code_map: dict[str, int]):
    if not isinstance(data, dict):
        return data, False
    docs = data.get("docs")
    if not isinstance(docs, dict) or "types" not in docs:
        return data, False
    old = docs.get("types") or []
    if not isinstance(old, list):
        return data, False
    converted: list[int] = []
    for raw in old:
        value = None
        if isinstance(raw, bool):
            value = None
        elif isinstance(raw, int):
            value = raw if raw in code_map.values() else None
        else:
            text = str(raw or "").strip()
            if text.isdigit():
                number = int(text)
                value = number if number in code_map.values() else None
            else:
                value = code_map.get(text)
        if value is not None and value not in converted:
            converted.append(value)
    if converted != old:
        docs["types"] = converted
        return data, True
    return data, False


def expand_platforms(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        platform_cols = _columns(cur, "platforms")
        if "legacy_type" not in platform_cols:
            cur.execute('ALTER TABLE "platforms" ADD COLUMN "legacy_type" integer')
        cur.execute('SELECT "code", "sortno" FROM "platforms" ORDER BY "sortno", "code"')
        codes = [str(row[0]) for row in cur.fetchall()]
        assigned: dict[str, int] = {}
        used: set[int] = set()
        preferred = {"standard": 0, "newmedia": 1}
        for code in codes:
            wanted = preferred.get(code)
            if wanted is not None and wanted not in used:
                assigned[code] = wanted
                used.add(wanted)
        next_value = 0
        for code in codes:
            if code in assigned:
                continue
            while next_value in used:
                next_value += 1
            assigned[code] = next_value
            used.add(next_value)
        for code, legacy in assigned.items():
            cur.execute(
                'UPDATE "platforms" SET "legacy_type" = %s WHERE "code" = %s',
                [legacy, code],
            )
        cur.execute('ALTER TABLE "platforms" ALTER COLUMN "legacy_type" SET NOT NULL')
        cur.execute(
            "SELECT 1 FROM pg_constraint WHERE conname = 'uniq_platforms_legacy_type' "
            "AND conrelid = 'platforms'::regclass"
        )
        if not cur.fetchone():
            cur.execute(
                'ALTER TABLE "platforms" ADD CONSTRAINT "uniq_platforms_legacy_type" '
                'UNIQUE ("legacy_type")'
            )

        code_map = assigned
        ApiToken = apps.get_model("core", "ApiToken")
        for token in ApiToken.objects.all().iterator():
            data, changed = _scope_with_legacy(token.data_scope, code_map)
            if changed:
                ApiToken.objects.filter(pk=token.pk).update(data_scope=data)
        ApiTokenAudit = apps.get_model("core", "ApiTokenAudit")
        for audit in ApiTokenAudit.objects.all().iterator():
            before, cb = _scope_with_legacy(audit.before_json, code_map)
            after, ca = _scope_with_legacy(audit.after_json, code_map)
            if cb or ca:
                ApiTokenAudit.objects.filter(pk=audit.pk).update(
                    before_json=before, after_json=after,
                )

        doc_cols = _columns(cur, "doc")
        if "type" not in doc_cols:
            cur.execute('ALTER TABLE "doc" ADD COLUMN "type" bigint')
        cur.execute(
            'UPDATE "doc" d SET "type" = p."legacy_type" FROM "platforms" p '
            'WHERE p."code" = d."platform_id"'
        )
        fallback = next((value for code, value in assigned.items() if code == "standard"), 0)
        cur.execute('UPDATE "doc" SET "type" = %s WHERE "type" IS NULL', [fallback])
        cur.execute('ALTER TABLE "doc" DROP CONSTRAINT IF EXISTS "fk_doc_platform"')
        cur.execute('DROP INDEX IF EXISTS "idx_doc_platform_data"')
        if "platform_id" in doc_cols:
            cur.execute('ALTER TABLE "doc" DROP COLUMN "platform_id" CASCADE')
        cur.execute(
            'CREATE INDEX IF NOT EXISTS "idx_doc_type_data" ON "doc" ("type", "DocData")'
        )
        cur.execute(
            'ALTER TABLE "doc" ADD CONSTRAINT "fk_doc_platform" '
            'FOREIGN KEY ("type") REFERENCES "platforms"("legacy_type")'
        )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0027_doc_display_field_names"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(converge_platforms, expand_platforms),
            ],
            state_operations=[
                migrations.RemoveIndex(
                    model_name="doc",
                    name="idx_doc_type_data",
                ),
                migrations.RemoveField(model_name="doc", name="platform"),
                migrations.AlterModelOptions(
                    name="platform",
                    options={
                        "managed": True,
                        "db_table": "platforms",
                        "ordering": ["sortno", "code"],
                    },
                ),
                migrations.RemoveField(model_name="platform", name="legacy_type"),
                migrations.AddField(
                    model_name="doc",
                    name="platform",
                    field=models.ForeignKey(
                        db_default="standard",
                        default="standard",
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="docs",
                        to="core.platform",
                    ),
                ),
                migrations.AddIndex(
                    model_name="doc",
                    index=models.Index(
                        fields=["platform", "submitted_at"],
                        name="idx_doc_platform_data",
                    ),
                ),
            ],
        ),
    ]
