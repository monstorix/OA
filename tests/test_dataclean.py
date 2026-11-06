"""`core.dataclean` 的规则判定与 `manage.py docclean scan` 的只读契约。"""

from __future__ import annotations

import io
import json
from datetime import datetime

import pytest
from django.core.management import call_command

from core import dataclean
from core.models import Doc


@pytest.mark.unit
def test_clean_text_has_zero_score():
    score, hits = dataclean.analyze_text("今天上午召开会议强调安全生产。")
    assert score == 0
    assert hits == []


@pytest.mark.unit
@pytest.mark.parametrize("text,code", [
    ("正文\ufffd正文", "replacement_char"),
    ("正文\x01正文", "control_char"),
    ("正文\x00正文", "nul_or_escape"),
    ("正文\ue123正文", "private_use"),
    ("锟斤拷", "mojibake"),
    ("标题????待补", "question_run"),
    ("<!-- o:p -->", "html_residue"),
    ("Microsoft Word 文档", "convert_artifact"),
])
def test_single_rule_detected(text, code):
    score, hits = dataclean.analyze_text(text)
    assert score >= 5
    assert [hit.code for hit in hits] == [code]
    assert hits[0].count == 1


@pytest.mark.unit
def test_score_is_capped_and_samples_have_context():
    text = "正文" * 30 + "\ufffd" + "正文" * 30 + "\x01" + "\x00"
    score, hits = dataclean.analyze_text(text)
    assert score == 100
    assert {hit.code for hit in hits} == {"replacement_char", "control_char", "nul_or_escape"}
    assert all("…" in hit.sample or hit.sample for hit in hits)
    assert any("…" in hit.sample for hit in hits)


@pytest.mark.unit
def test_analyze_doc_merges_html_and_plain_rules():
    content = "<!-- o:p --><p>正文\ufffd</p>"
    plain = "正文\ufffd"
    score, hits = dataclean.analyze_doc(content, plain)
    assert score == 50  # replacement 40 + html_residue 10
    assert {hit.code for hit in hits} == {"replacement_char", "html_residue"}
    assert dataclean.summarize(hits) == {"replacement_char": 1, "html_residue": 1}


@pytest.mark.unit
def test_csv_writer(tmp_path):
    path = tmp_path / "clean.csv"
    rows = [{
        "id": 7, "score": 40, "title": "含乱码", "reporter": 2,
        "gjdate": "2024-01-02", "status": 1,
        "rules": {"replacement_char": 1}, "samples": ["…正文\ufffd正文…"],
    }]
    from core.management.commands.docclean import Command

    Command._write_csv(str(path), rows)
    text = path.read_text(encoding="utf-8")
    assert text.splitlines()[0] == "doc_id,score,title,reporter,gjdate,status,rules,sample"
    assert "含乱码" in text and "replacement_char" in text


@pytest.mark.integration
@pytest.mark.django_db
def test_scan_reports_dirty_docs_without_writing():
    clean = Doc.objects.create(DocTitle="干净稿", DocContent="<p>正常正文</p>")
    dirty = Doc.objects.create(
        DocTitle="乱码稿", DocContent="<p>正文\ufffd\x01需要复核</p>")
    out = io.StringIO()
    call_command("docclean", "scan", "--json", "--min-score", "0", stdout=out)
    payload = json.loads(out.getvalue())
    assert payload["scanned"] == 2
    assert payload["suspicious"] == 2
    by_id = {row["id"]: row for row in payload["rows"]}
    assert by_id[clean.id]["score"] == 0
    assert set(by_id[dirty.id]["rules"]) == {"replacement_char", "control_char"}

    # 只读：命令跑完后正文与稿件数都不变
    assert Doc.objects.count() == 2
    dirty.refresh_from_db()
    assert "\ufffd" in dirty.DocContent


@pytest.mark.integration
@pytest.mark.django_db
def test_scan_ids_and_deleted_filter():
    live = Doc.objects.create(DocTitle="在用", DocContent="正文\ufffd")
    removed = Doc.objects.create(DocTitle="回收站", DocContent="正文\ufffd")
    removed.deleted_at = datetime(2024, 1, 1, 0, 0, 0)
    removed.save(update_fields=["deleted_at"])

    out = io.StringIO()
    call_command("docclean", "scan", "--json", "--min-score", "0", stdout=out)
    payload = json.loads(out.getvalue())
    assert payload["scanned"] == 1
    assert payload["rows"][0]["id"] == live.id

    out = io.StringIO()
    call_command("docclean", "scan", "--json", "--min-score", "0",
                 "--include-deleted", stdout=out)
    payload = json.loads(out.getvalue())
    assert {row["id"] for row in payload["rows"]} == {live.id, removed.id}

    out = io.StringIO()
    call_command("docclean", "scan", "--json", "--min-score", "0",
                 "--ids", str(removed.id), stdout=out)
    payload = json.loads(out.getvalue())
    assert payload["scanned"] == 1
    assert payload["rows"][0]["id"] == removed.id
