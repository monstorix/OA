"""`manage.py migratelegacy`：纯逻辑 helper、只读 status 与模拟 doc_old 的迁入契约。"""

from __future__ import annotations

import io
import json
from datetime import datetime

import pytest
from django.core.management import call_command
from django.db import connection

from core import legacy_migrate
from core.models import Doc, DocOldMap


@pytest.mark.unit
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


DOC_OLD_DDL = """
CREATE TABLE doc_old (
    id integer PRIMARY KEY,
    "DocTitle" text,
    "DocContent" text,
    "DocData" text,
    "Reporter" integer,
    "gjdata" text,
    modder integer,
    modtime text,
    status integer,
    type integer
)
"""

# 按旧 Access 遗留字段模拟：0/悬空记者、斜杠日期、超范围 status、NULL 正文
DOC_OLD_ROWS = [
    (1, "旧稿A", "正文A", "2024-03-05 10:00:00", 0, "2024-03-06",
     0, "2024-03-05 09:00:00", 2, 0),
    (2, "旧稿B", "正文B", "2024/03/06", 999, None, 999, None, 9, 1),
    (3, "旧稿C", "", "2024-03-07", 0, "", 0, "", 1, 0),
    (4, "旧稿D", None, None, 0, None, 0, None, 0, 0),
]

INSERT_DOC_OLD = """
INSERT INTO doc_old (id, "DocTitle", "DocContent", "DocData", "Reporter",
                     "gjdata", modder, modtime, status, type)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_import_simulated_doc_old_and_rerun_is_idempotent():
    """生产 doc_old 已全量迁入，只能用模拟数据验证 CLI 主路径与台账幂等。"""
    with connection.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS doc_old")
        cur.execute(DOC_OLD_DDL)
        for row in DOC_OLD_ROWS:
            cur.execute(INSERT_DOC_OLD, list(row))
    try:
        out = io.StringIO()
        call_command("migratelegacy", "import", "--batch", "2",
                     "--until-empty", "--json", stdout=out)
        payload = json.loads(out.getvalue())
        assert payload["ok"] is True
        assert payload["migrated"] == len(DOC_OLD_ROWS)
        assert payload["remaining"] == 0
        assert payload["errors"] == []
        assert len(payload["batches"]) == 2, "4 行 / 每批 2 行"

        docs = list(Doc.objects.order_by("id"))
        assert [d.title for d in docs] == ["旧稿A", "旧稿B", "旧稿C", "旧稿D"]
        assert docs[0].submitted_at == datetime(2024, 3, 5, 10, 0)
        assert docs[0].play_at == datetime(2024, 3, 6)
        assert docs[1].submitted_at is None, "斜杠日期与页面口径一致，降级为 NULL"
        assert docs[2].submitted_at == datetime(2024, 3, 7)
        assert [d.reporter_id for d in docs] == [None] * 4, "0/悬空记者一律置空"
        assert [d.status for d in docs] == [2, 0, 1, 0], "超范围 status 归 0"
        assert [d.platform_id for d in docs] == [
            "standard", "newmedia", "standard", "standard",
        ]

        ledger = list(DocOldMap.objects.order_by("old_id"))
        assert [m.old_id for m in ledger] == [1, 2, 3, 4]
        assert [m.doc_id for m in ledger] == [d.id for d in docs]
        assert [m.old_reporter for m in ledger] == [None, 999, None, None], (
            "悬空记者保留在台账，便于追溯")

        # 幂等重跑：没有待迁行，不新建稿件、不重复写台账
        out = io.StringIO()
        call_command("migratelegacy", "import", "--until-empty", "--json", stdout=out)
        again = json.loads(out.getvalue())
        assert again["migrated"] == 0
        assert again["remaining"] == 0
        assert Doc.objects.count() == len(DOC_OLD_ROWS)
        assert DocOldMap.objects.count() == len(DOC_OLD_ROWS)

        # dry-run 只报待迁数
        out = io.StringIO()
        call_command("migratelegacy", "import", "--dry-run", "--json", stdout=out)
        dry = json.loads(out.getvalue())
        assert dry["planned"] == 0
        assert dry["remaining"] == 0
    finally:
        with connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS doc_old")
