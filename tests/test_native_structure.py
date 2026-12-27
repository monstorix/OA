"""native 组迁入（结构契约）：模型构造与冻结 DDL 的对应关系。

不需要连库的部分放在这里（默认套件即覆盖）；迁移登记与库上读写见
`tests/test_schema_integration.py`。
"""

from __future__ import annotations

import pytest
from django.apps import apps
from django.db import models

from core.models import Doc, DocEditLock, DocReporter, DocTag, OAUser

pytestmark = pytest.mark.unit


def test_models_use_native_constructs():
    assert Doc._meta.managed is True, "Doc 仍是 managed=False"
    assert isinstance(Doc._meta.get_field("plain"), models.GeneratedField)
    assert isinstance(Doc._meta.get_field("title_plain"), models.GeneratedField)
    for model in (DocTag, DocReporter, DocEditLock):
        assert isinstance(model._meta.pk, models.CompositePrimaryKey), \
            "%s 未使用复合主键" % model.__name__
    assert DocTag._meta.get_field("doc").remote_field.model is Doc
    assert DocReporter._meta.get_field("user").remote_field.model is OAUser
    assert Doc._meta.get_field("ver").db_default == 1
    assert Doc._meta.get_field("pool").db_default == 0


def test_generated_field_checks_reference_source_columns():
    from core.db_schema import _expression_columns

    assert _expression_columns(
        Doc._meta.get_field("plain").expression, Doc) == {"DocContent"}
    assert _expression_columns(
        Doc._meta.get_field("title_plain").expression, Doc) == {"DocTitle"}


def test_schema_audit_helpers_normalize_defaults_and_conditions():
    from django.db import models

    from core.db_schema import _condition_columns, _normalize_default

    assert _normalize_default("'standard'::character varying") == "standard"
    assert _normalize_default("true") == _normalize_default(True) == "true"
    assert _normalize_default("false") == _normalize_default(False) == "false"
    assert _normalize_default("0") == "0"
    assert _normalize_default(None) == ""
    assert _condition_columns(models.Q(ver__gte=1), Doc) == ("ver",)
    assert _condition_columns(models.Q(pool__in=(0, 1)), Doc) == ("pool",)


def _model_tables() -> set[str]:
    return {model._meta.db_table for model in apps.get_app_config("core").get_models()}


# 0001 是冻结的初始结构，不回填后续迁移新增的表；新表由各自 migration 建出。
POST_0001_TABLES = {
    "api_token", "api_token_audit", "doc_clean_log", "output_tpl",
    "form_type", "static_token", "login_attempts", "doc_edit_tab_locks",
    "tag_rules", "platforms", "role_profiles",
    "review_flows", "review_stages", "doc_reviews", "review_presets",
    "doc_review_edits", "system_log",
    "wechat_style",
    "oauth_client", "oauth_grant", "oauth_code", "oauth_device_code", "oauth_token",
    "output_bindings", "rundown_snapshots", "rundown_item_columns",
}  # 0005 / 0016 / 0006 / 0007 / 0009 / 0010 / 0017 / 0018 / 0019 / 0020 / 0021 / 0023 / 0030 / 0034 / 0036 / 0040 / 0044 / 0047（含自动多对多表）
# 0001 建出、后由 0012 拆除的旧网页版式表。
REMOVED_TABLES = {"rundown_tpl", "docform_tpl"}


def _frozen_tables(tables) -> set[str]:
    # 0001 冻结 DDL 仍用历史表名 oauser；0023 已将其重命名为 users。
    return {
        "users" if name == "oauser" else name
        for name, _ in tables
    }


def test_mariadb_frozen_ddl_covers_models():
    from core.migrations._schema_mariadb import TABLES

    ddl_tables = _frozen_tables(TABLES) | POST_0001_TABLES
    ddl_tables -= REMOVED_TABLES
    assert _model_tables() == ddl_tables, \
        "冻结 DDL 与模型表不一致：缺 %s / 多 %s" % (
            sorted(_model_tables() - ddl_tables), sorted(ddl_tables - _model_tables()))


def test_postgres_frozen_ddl_covers_models():
    from core.migrations._schema_postgres import POST_DDL, TABLES as PG_TABLES

    ddl_tables = _frozen_tables(PG_TABLES) | POST_0001_TABLES
    ddl_tables -= REMOVED_TABLES
    assert _model_tables() == ddl_tables, \
        "PG DDL 与模型表不一致：缺 %s / 多 %s" % (
            sorted(_model_tables() - ddl_tables), sorted(ddl_tables - _model_tables()))
    doc_ddl = dict(PG_TABLES)["doc"]
    assert '"DocPlain" text' in doc_ddl and "GENERATED ALWAYS" not in doc_ddl, \
        "PG DocPlain 应为普通列 + 触发器"
    joined = "\n".join(POST_DDL)
    assert "oa_doc_plain_trigger" in joined and "pg_trgm" in joined, \
        "PG 迁移缺少生成列触发器/trgm"
