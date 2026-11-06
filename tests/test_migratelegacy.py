"""`manage.py migratelegacy`：纯逻辑 helper 与只读 status 的 JSON 契约。"""

from __future__ import annotations

import io
import json
from datetime import datetime

import pytest
from django.core.management import call_command

from core import legacy_migrate

pytestmark = pytest.mark.unit


def test_column_filter_and_datetime_parse():
    """doc_old 列过滤与 Access 日期解析都不依赖数据库。"""
    names, optional = legacy_migrate.select_legacy_columns(
        {"DocTitle", "DocContent", "Reporter", "status", "gjdata", "note"}
    )
    assert names == ["DocTitle", "DocContent", "Reporter"]
    assert optional == ["gjdata", "status"]

    assert legacy_migrate.legacy_datetime("2026-01-02 03:04:05") == datetime(
        2026, 1, 2, 3, 4, 5)
    assert legacy_migrate.legacy_datetime("2026-01-02") == datetime(2026, 1, 2)
    assert legacy_migrate.legacy_datetime("") is None
    assert legacy_migrate.legacy_datetime("不是日期") is None
    assert legacy_migrate.legacy_datetime(None) is None


@pytest.mark.integration
@pytest.mark.django_db
def test_status_json_in_empty_test_db():
    """空测试库（pytest-django 建库）里 status 只读且能正常返回 JSON。"""
    out = io.StringIO()
    call_command("migratelegacy", "status", "--json", stdout=out)
    payload = json.loads(out.getvalue())
    assert payload["ok"] is True
    assert {"engine", "structure", "data", "doc_old", "doc_count"} <= payload.keys()
    assert payload["doc_old"]["exists"] is False, "迁移链不应创建 doc_old 表"
    assert payload["structure"]["structure_ok"] is True
