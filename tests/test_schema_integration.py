"""数据库结构集成测试：验证迁移链最终形态（需独立 PG 测试库）。

默认不执行；在具备 CREATEDB 的测试角色/CI 环境里：
    pytest -m integration tests/test_schema_integration.py
"""

from __future__ import annotations

import pytest
from django.db import connection

pytestmark = pytest.mark.integration


@pytest.mark.django_db
def test_token_columns_are_dropped():
    """0004 之后 doc 表不应再有 bigram 词元列。"""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'doc'"
        )
        columns = {row[0].lower() for row in cur.fetchall()}
    assert "doctokens" not in columns
    assert "doctitletokens" not in columns


@pytest.mark.django_db
def test_legacy_role_columns_absent():
    """PG 模型本就不映射 urole/sflk，迁移链也不应创建它们。"""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'users'"
        )
        columns = {row[0].lower() for row in cur.fetchall()}
    assert "urole" not in columns
    assert "sflk" not in columns


@pytest.mark.django_db
def test_plain_columns_are_generated():
    """PG 侧 DocPlain/DocTitlePlain 是真实 GENERATED STORED 列，不再依赖触发器。"""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT column_name, is_generated, generation_expression "
            "FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'doc' "
            "AND column_name IN ('DocPlain', 'DocTitlePlain')"
        )
        generated = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
        cur.execute(
            "SELECT tgname FROM pg_trigger "
            "WHERE tgrelid = 'doc'::regclass AND NOT tgisinternal"
        )
        triggers = {row[0] for row in cur.fetchall()}
    assert generated.get("DocPlain", ("", ""))[0] == "ALWAYS"
    assert generated.get("DocTitlePlain", ("", ""))[0] == "ALWAYS"
    assert "DocTitle" in generated.get("DocTitlePlain", ("", ""))[1]
    assert "DocContent" in generated.get("DocPlain", ("", ""))[1]
    assert "trg_oa_doc_plain" not in triggers


@pytest.mark.django_db
def test_trgm_expression_indexes_exist():
    """0003 的 pg_trgm GIN 表达式索引必须随迁移建好。"""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
            "AND indexname IN ('idx_doc_plain_trgm', 'idx_doc_title_trgm')"
        )
        indexes = {row[0] for row in cur.fetchall()}
    assert indexes == {"idx_doc_plain_trgm", "idx_doc_title_trgm"}


@pytest.mark.django_db
def test_generated_columns_compute_plain():
    """写入正文后生成列应去掉 HTML 与空白。"""
    from core.models import Doc

    doc = Doc.objects.create(title=" 标 题 ", content="<p>正 文</p>")
    doc.refresh_from_db()
    assert doc.plain == "正文"
    assert doc.title_plain == "标题"


@pytest.mark.django_db
def test_migration_applied_and_models_in_sync():
    """迁移已登记，且模型层不再产生待生成的迁移。"""
    from django.core.management import call_command
    from django.db.migrations.recorder import MigrationRecorder

    applied = MigrationRecorder(connection).applied_migrations()
    assert ("core", "0001_initial") in applied, "core.0001_initial 未登记"
    try:
        call_command("makemigrations", "core", check=True, dry_run=True, verbosity=0)
    except SystemExit as exc:
        assert exc.code == 0, "模型与迁移状态不一致（makemigrations --check 失败）"


@pytest.mark.django_db
def test_migration_0047_backfill_handles_existing_rows():
    """0047 的 RunPython 在存量库会进入循环：历史模型没有自定义类常量，不能引用 SCOPE_*。"""
    from datetime import date, datetime
    from importlib import import_module

    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None, ignore_no_migrations=True)
    state = loader.project_state(("core", "0047_rundown_p3_binding_snapshot_lock"))
    apps = state.apps
    Rundown = apps.get_model("core", "Rundown")
    RundownCol = apps.get_model("core", "RundownCol")
    OutputBinding = apps.get_model("core", "OutputBinding")
    col = RundownCol.objects.create(
        name="__mig_col__", sortno=0, template_code="rd_col_t",
    )
    rd = Rundown.objects.create(
        rdate=date(2026, 12, 20), title="__mig_rd__", colname="__mig_col__",
        template_code="rd_out_t", status=2, creator_name="tester",
        create_time=datetime(2026, 12, 20, 8, 0),
    )
    module = import_module("core.migrations.0047_rundown_p3_binding_snapshot_lock")
    module.backfill_bindings_and_lock(apps, None)
    assert OutputBinding.objects.filter(
        scope=2, rundown_id=rd.id, profile_code="rd_out_t",
    ).exists()
    assert OutputBinding.objects.filter(
        scope=1, column_id=col.id, profile_code="rd_col_t",
    ).exists()
    rd.refresh_from_db()
    assert rd.locked is True


@pytest.mark.django_db
def test_schema_matches_models():
    """迁移链最终物理结构必须与模型声明一致（结构对账基线）。"""
    from core.db_schema import audit_schema

    result = audit_schema()
    assert result["ok"], "模型与物理库结构存在差异：%s" % result["issues"]


@pytest.mark.django_db
def test_schema_audit_detects_nullability_and_constraint_drift(monkeypatch):
    """列元数据/约束被改坏时，新对账项应能报出具体问题。"""
    from core import db_schema

    real_column_info = db_schema._column_info

    def drift_column_info(cur, table):
        info = real_column_info(cur, table)
        if table == "doc" and "ver" in info:
            info["ver"] = dict(info["ver"], nullable=True)
        return info

    real_constraints = connection.introspection.get_constraints

    def drift_constraints(cur, table):
        result = real_constraints(cur, table)
        if table == "tags":
            result.pop("uniq_tag_name_kind", None)
        return result

    monkeypatch.setattr(db_schema, "_column_info", drift_column_info)
    monkeypatch.setattr(
        connection.introspection, "get_constraints", drift_constraints)
    result = db_schema.audit_schema()
    kinds = {(issue["table"], issue["kind"]) for issue in result["issues"]}
    assert ("doc", "nullability_mismatch") in kinds
    assert ("tags", "constraint_missing") in kinds or ("tags", "constraint_mismatch") in kinds


@pytest.mark.django_db
def test_generated_columns_and_composite_primary_keys_roundtrip():
    """生成列重算 + 复合主键关联/分配表可读写。"""
    from datetime import datetime

    from core.models import Doc, DocReporter, DocTag, OAUser, Tag

    user = OAUser.objects.create(username="__native__")
    doc = Doc.objects.create(
        title="原 生 结 构", content="<p>天 气</p>",
        reporter_id=user.id, platform_id="standard", status=0, submitted_at=datetime(2026, 1, 1),
    )
    tag = Tag.objects.create(name="__native_tag__", kind=2)
    try:
        doc.refresh_from_db()
        assert doc.ver == 1 and doc.pool == 0, "db_default 未生效：%s/%s" % (doc.ver, doc.pool)
        assert doc.title_plain == "原生结构", "标题生成列不符：%r" % doc.title_plain
        assert doc.plain == "天气", "正文生成列不符：%r" % doc.plain

        DocTag.objects.create(doc_id=doc.id, tag_id=tag.id)
        assert DocTag.objects.filter(doc_id=doc.id, tag_id=tag.id).exists(), \
            "复合主键关联写入/查询失败"
        DocReporter.objects.create(doc_id=doc.id, user_id=user.id, score=9.5)
        assert DocReporter.objects.filter(doc_id=doc.id, user_id=user.id).exists(), \
            "doc_reporters 复合主键写入失败"
    finally:
        DocTag.objects.filter(doc_id=doc.id).delete()
        DocReporter.objects.filter(doc_id=doc.id).delete()
        tag.delete()
        Doc.objects.filter(pk=doc.id).delete()
        user.delete()
