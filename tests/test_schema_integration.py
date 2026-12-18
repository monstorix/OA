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
def test_docplain_is_trigger_maintained():
    """PG 侧 DocPlain/DocTitlePlain 是普通列 + BEFORE 触发器（不是 database generated）。"""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT column_name, is_generated FROM information_schema.columns "
            "WHERE table_name = 'doc' AND column_name IN ('DocPlain', 'DocTitlePlain')"
        )
        generated = dict(cur.fetchall())
        cur.execute(
            "SELECT tgname FROM pg_trigger "
            "WHERE tgrelid = 'doc'::regclass AND NOT tgisinternal"
        )
        triggers = {row[0] for row in cur.fetchall()}
    assert generated.get("DocPlain") == "NEVER"
    assert generated.get("DocTitlePlain") == "NEVER"
    assert "trg_oa_doc_plain" in triggers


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
def test_trigger_computes_plain_columns():
    """写入正文后触发器应去掉 HTML 与空白，历史值灌入逻辑不在本用例覆盖。"""
    from core.models import Doc

    doc = Doc.objects.create(DocTitle=" 标 题 ", DocContent="<p>正 文</p>")
    doc.refresh_from_db()
    assert doc.DocPlain == "正文"
    assert doc.DocTitlePlain == "标题"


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
def test_schema_matches_models():
    """迁移链最终物理结构必须与模型声明一致（结构对账基线）。"""
    from core.db_schema import audit_schema

    result = audit_schema()
    assert result["ok"], "模型与物理库结构存在差异：%s" % result["issues"]


@pytest.mark.django_db
def test_generated_columns_and_composite_primary_keys_roundtrip():
    """生成列重算 + 复合主键关联/分配表可读写。"""
    from datetime import datetime

    from core.models import Doc, DocReporter, DocTag, OAUser, Tag

    user = OAUser.objects.create(username="__native__")
    doc = Doc.objects.create(
        DocTitle="原 生 结 构", DocContent="<p>天 气</p>",
        reporter_id=user.id, platform_id=0, status=0, DocData=datetime(2026, 1, 1),
    )
    tag = Tag.objects.create(name="__native_tag__", kind=2)
    try:
        doc.refresh_from_db()
        assert doc.ver == 1 and doc.pool == 0, "db_default 未生效：%s/%s" % (doc.ver, doc.pool)
        assert doc.DocTitlePlain == "原生结构", "标题生成列不符：%r" % doc.DocTitlePlain
        assert doc.DocPlain == "天气", "正文生成列不符：%r" % doc.DocPlain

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
