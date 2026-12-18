"""dbport 组迁入：可移植性工具的纯函数与只读盘点。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from django.db import connection

from core import dbport

pytestmark = pytest.mark.unit


def test_generated_expression_rewrite():
    expr = ("regexp_replace(regexp_replace(coalesce(`DocContent`,''),"
            "'<[^>]+>',' '),'[[:space:]　]+','')")
    out = dbport.pg_generated_expr(expr)
    assert out.count(", 'g'") == 2, "嵌套 regexp_replace 未各自补 'g'：%s" % out
    assert '"DocContent"' in out, "标识符未改为双引号：%s" % out
    expected = ("regexp_replace(regexp_replace(coalesce(\"DocContent\",''),"
                " '<[^>]+>', ' ', 'g'), '" + dbport.PG_SPACE_CLASS + "+', '', 'g')")
    assert out == expected, out
    assert "\\u00A0" in out and "\\u200B" in out, "未补 NBSP/零宽空白：%s" % out

    cols = [
        dbport.Column("id", 1, "int", "int(11)", False, None, extra="auto_increment"),
        dbport.Column("DocPlain", 2, "longtext", "longtext", True, None,
                      genexpr="regexp_replace(`DocTitle`,'[[:space:]]+','')"),
    ]
    table = dbport.TableMeta(name="doc", columns=cols, pk=["id"])
    copied = dbport.create_table_sql(table, "public", copy_generated=True)
    assert "GENERATED ALWAYS AS" not in copied and '"DocPlain" text' in copied, copied


def test_encode_decode_roundtrip():
    values = [None, "天气", 7, bytes(b"\x01"), Decimal("9.5"),
              datetime(2026, 11, 5, 8, 0, 0, 6000), date(2026, 11, 5)]
    cols = [dbport.Column("x", 1, t, t, True, None) for t in
            ("text", "text", "int", "bit", "decimal", "datetime", "date")]
    for value, col in zip(values, cols):
        back = dbport.decode(dbport.encode(value), col)
        if isinstance(value, bytes):
            assert back is True, "bit(1) 应归一为 bool"
        else:
            assert back == value, "%r 往返不一致：%r" % (value, back)


@pytest.mark.parametrize("ctype,dtype,want", [
    ("int(11)", "int", "integer"),
    ("bigint(20)", "bigint", "bigint"),
    ("longtext", "longtext", "text"),
    ("datetime", "datetime", "timestamp without time zone"),
    ("bit(1)", "bit", "boolean"),
    ("decimal(4,1)", "decimal", "numeric(4,1)"),
    ("varchar(20)", "varchar", "varchar(20)"),
])
def test_pg_type_mapping(ctype, dtype, want):
    assert dbport.pg_type(dbport.Column("x", 1, dtype, ctype, True, None)) == want


def test_fulltext_to_trigram_plan():
    cols = [
        dbport.Column("DocPlain", 1, "longtext", "longtext", True, None,
                      genexpr="regexp_replace(`DocContent`,'<[^>]+>',' ')"),
        dbport.Column("DocTitlePlain", 2, "mediumtext", "mediumtext", True, None,
                      genexpr="regexp_replace(`DocTitle`,'[[:space:]]+','')"),
        dbport.Column("DocTokens", 3, "mediumtext", "mediumtext", True, None),
    ]
    table = dbport.TableMeta(
        name="doc", columns=cols,
        indexes=[dbport.Index("ft_doc", False, "FULLTEXT", ["DocTokens"])])
    plans = dbport.trigram_plan(table)
    assert {p["column"] for p in plans} == {"DocPlain"}, plans


def test_readonly_audit_on_mariadb():
    if connection.vendor != "mysql":
        pytest.skip("PG 后端跳过 MariaDB dbport audit")
    report = dbport.audit()
    assert len(report["tables"]) >= 15, "盘点表数异常"
    assert report["portability"]["generated_columns"] >= 2, "生成列未计入"
    assert report["portability"]["fulltext_indexes"] >= 3, "FULLTEXT 未计入"
    fp = dbport.fingerprint()
    assert len(fp["tables"]) >= 15, "结构指纹表数异常"
    assert len(fp["digest"]) == 64, "结构指纹长度异常"
    assert fp == dbport.fingerprint(), "两次结构指纹不一致"


def test_audit_lines_render_report():
    report = {
        "source": {"engine": "mariadb", "version": "13", "database": "gjxt"},
        "tables": [{
            "table": "doc", "rows": 1, "columns": 2, "pk": ["id"],
            "indexes": 1, "fulltext": [], "generated": ["DocPlain"], "model": "Doc",
        }],
        "portability": {
            "generated_columns": 1, "fulltext_indexes": 0,
            "auto_increment_tables": 1, "composite_pk_tables": 0,
            "foreign_keys": 0, "bit_columns": 0, "non_utf8_columns": 0,
            "mixed_collations": {}, "zero_dates": 0, "nul_bytes": 0,
        },
        "deep": False,
        "model_drift": [],
        "generated_expressions": [
            {"table": "doc", "column": "DocPlain",
             "mariadb": "x", "postgresql": "y"},
        ],
    }
    lines = dbport.audit_lines(report)
    assert any("gjxt" in line for line in lines)
    assert any("生成列改写" in line for line in lines)
    assert any("无阻塞性漂移" in line for line in lines)
