"""`core.dataclean` 的规则判定、`docclean scan` 的只读契约，以及 apply/rollback。"""

from __future__ import annotations

import io
import json
from datetime import datetime

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from core import dataclean
from core.models import Doc, DocCleanLog, DocRevision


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


# ---------------------------------------------------------------- clean_text（A/B/C）
@pytest.mark.unit
def test_safe_removes_control_and_residue_but_keeps_text():
    text = "正文\x00\x01<o:p>甲</o:p><!-- 注释 -->{HYPERLINK \"x\"}" \
           "<style>p{}</style>PK\x03\x04\\x00"
    after, removed = dataclean.clean_text(text, "safe")
    assert after == "正文甲"
    assert set(removed) == {
        "nul_or_escape", "control_char", "html_residue", "convert_artifact",
    }
    # A 级必须保持 \t\n\r
    kept = "a\tb\nc\r"
    assert dataclean.clean_text(kept, "safe") == (kept, {})


@pytest.mark.unit
def test_c_level_is_never_touched():
    text = "正文\ufffd\ue123???Microsoft Word Normal.dot DataSource"
    assert dataclean.clean_text(text, "safe") == (text, {})
    assert dataclean.clean_text(text, "repair") == (text, {})


@pytest.mark.unit
def test_repair_fixes_double_encoding_and_placeholders():
    after, removed = dataclean.clean_text("â€™、Ã©、café、锟斤拷", "repair")
    assert after == "’、é、café、"
    assert removed["mojibake"] == 3      # â€™ + Ã© + 占位串

    # 安全模式不做映射修复
    raw = "â€™"
    assert dataclean.clean_text(raw, "safe") == (raw, {})


@pytest.mark.unit
def test_clean_text_is_idempotent():
    text = "<p>正文\x01â€™</p>"
    once, removed = dataclean.clean_text(text, "repair")
    assert removed
    twice, again = dataclean.clean_text(once, "repair")
    assert twice == once
    assert again == {}
    assert dataclean.analyze_text(once)[0] == 0


@pytest.mark.unit
def test_plain_text_matches_edit_page_rule():
    assert dataclean.plain_text("<p>正文&nbsp;内容</p>") == "正文 内容"


# ---------------------------------------------------------------- apply / rollback
@pytest.mark.integration
@pytest.mark.django_db
def test_apply_dry_run_makes_no_writes():
    doc = Doc.objects.create(DocTitle="乱码", DocContent="<p>正文\x01内容</p>")
    out = io.StringIO()
    call_command("docclean", "apply", "--ids", str(doc.id), "--json", stdout=out)
    payload = json.loads(out.getvalue())
    assert payload["dry_run"] is True
    assert payload["changed"] == 1
    assert payload["rows"][0]["log_id"] is None
    assert payload["rows"][0]["ver_after"] == doc.ver + 1

    doc.refresh_from_db()
    assert "\x01" in doc.DocContent
    assert doc.ver == 1
    assert DocCleanLog.objects.count() == 0
    assert DocRevision.objects.filter(doc_id=doc.id).count() == 0


@pytest.mark.integration
@pytest.mark.django_db
def test_apply_commit_updates_content_ver_revision_and_log():
    before = "<p>正文\x01内容</p>"
    doc = Doc.objects.create(DocTitle="乱码", DocContent=before)
    out = io.StringIO()
    call_command("docclean", "apply", "--ids", str(doc.id), "--commit", "--json",
                 stdout=out)
    row = json.loads(out.getvalue())["rows"][0]
    assert row["ver_before"] == 1 and row["ver_after"] == 2

    doc.refresh_from_db()
    assert doc.DocContent == "<p>正文内容</p>"
    assert doc.ver == 2
    assert doc.modtime is not None
    assert doc.DocPlain == "正文内容"          # PG 触发器重算
    rev = DocRevision.objects.get(doc_id=doc.id)
    assert rev.ver == 2 and rev.editor_id is None and rev.editor_name == "系统-清洗"
    assert rev.content == doc.DocContent

    log = DocCleanLog.objects.get(pk=row["log_id"])
    assert log.action == "apply" and log.mode == "safe" and log.score > 0
    assert log.rules == "control_char"
    assert log.ver_before == 1 and log.ver_after == 2
    assert log.before_content == before and log.after_content == doc.DocContent


@pytest.mark.integration
@pytest.mark.django_db
def test_apply_pure_markup_cleanup_keeps_ver_and_writes_log_only():
    doc = Doc.objects.create(DocTitle="残渣", DocContent="<p>正文</p><o:p></o:p>")
    out = io.StringIO()
    call_command("docclean", "apply", "--ids", str(doc.id), "--commit", "--json",
                 stdout=out)
    row = json.loads(out.getvalue())["rows"][0]
    assert row["ver_before"] == row["ver_after"] == 1

    doc.refresh_from_db()
    assert doc.DocContent == "<p>正文</p>"
    assert doc.ver == 1
    assert DocRevision.objects.filter(doc_id=doc.id).count() == 0
    assert DocCleanLog.objects.get(pk=row["log_id"]).rules == "html_residue"


@pytest.mark.integration
@pytest.mark.django_db
def test_apply_is_idempotent_and_reports_no_change_with_exit_2():
    doc = Doc.objects.create(DocTitle="乱码", DocContent="正文\x01")
    call_command("docclean", "apply", "--ids", str(doc.id), "--commit", "--json",
                 stdout=io.StringIO())
    out = io.StringIO()
    with pytest.raises(SystemExit) as exc:
        call_command("docclean", "apply", "--ids", str(doc.id), "--commit", "--json",
                     stdout=out)
    assert exc.value.code == 2
    assert json.loads(out.getvalue())["changed"] == 0
    assert DocCleanLog.objects.filter(doc_id=doc.id).count() == 1


@pytest.mark.integration
@pytest.mark.django_db
def test_apply_scope_skips_recycle_bin_and_includes_pool():
    removed = Doc.objects.create(DocTitle="回收站", DocContent="正文\x01",
                                 deleted_at=datetime(2024, 1, 1))
    cold = Doc.objects.create(DocTitle="冷库", DocContent="正文\x01", pool=1)

    out = io.StringIO()
    with pytest.raises(SystemExit) as exc:
        call_command("docclean", "apply", "--ids", str(removed.id), "--json", stdout=out)
    assert exc.value.code == 2
    payload = json.loads(out.getvalue())
    assert payload["scanned"] == 0 and payload["deleted_skipped"] == [removed.id]
    removed.refresh_from_db()
    assert "\x01" in removed.DocContent

    out = io.StringIO()
    call_command("docclean", "apply", "--ids", str(cold.id), "--commit", "--json",
                 stdout=out)
    assert json.loads(out.getvalue())["changed"] == 1
    cold.refresh_from_db()
    assert cold.DocContent == "正文"


@pytest.mark.integration
@pytest.mark.django_db
def test_rollback_restores_content_and_refuses_second_time():
    before = "正文\x01内容"
    doc = Doc.objects.create(DocTitle="乱码", DocContent=before)
    out = io.StringIO()
    call_command("docclean", "apply", "--ids", str(doc.id), "--commit", "--json",
                 stdout=out)
    log_id = json.loads(out.getvalue())["rows"][0]["log_id"]

    # dry-run 不写库
    call_command("docclean", "rollback", "--log", str(log_id), "--json",
                 stdout=io.StringIO())
    doc.refresh_from_db()
    assert doc.DocContent == "正文内容"

    out = io.StringIO()
    call_command("docclean", "rollback", "--log", str(log_id), "--commit", "--json",
                 stdout=out)
    payload = json.loads(out.getvalue())
    assert payload["restored"] is True
    doc.refresh_from_db()
    assert doc.DocContent == before
    assert doc.ver == 3
    assert DocRevision.objects.filter(doc_id=doc.id).count() == 2
    original = DocCleanLog.objects.get(pk=log_id)
    assert original.rolled_back_at is not None
    new_log = DocCleanLog.objects.get(pk=payload["new_log_id"])
    assert new_log.action == "rollback" and new_log.after_content == before

    with pytest.raises(CommandError):
        call_command("docclean", "rollback", "--log", str(log_id), "--commit",
                     stdout=io.StringIO())


@pytest.mark.integration
@pytest.mark.django_db
def test_rollback_refuses_when_doc_changed_after_clean():
    doc = Doc.objects.create(DocTitle="乱码", DocContent="正文\x01")
    out = io.StringIO()
    call_command("docclean", "apply", "--ids", str(doc.id), "--commit", "--json",
                 stdout=out)
    log_id = json.loads(out.getvalue())["rows"][0]["log_id"]
    Doc.objects.filter(pk=doc.id).update(DocContent="人工改过")

    with pytest.raises(CommandError):
        call_command("docclean", "rollback", "--log", str(log_id), "--commit",
                     stdout=io.StringIO())
    doc.refresh_from_db()
    assert doc.DocContent == "人工改过"


@pytest.mark.integration
@pytest.mark.django_db
def test_apply_repair_mode_fixes_double_encoding():
    doc = Doc.objects.create(DocTitle="乱码", DocContent="<p>â€™正文</p>")
    out = io.StringIO()
    call_command("docclean", "apply", "--ids", str(doc.id), "--mode", "repair",
                 "--commit", "--json", stdout=out)
    row = json.loads(out.getvalue())["rows"][0]
    assert row["rules"] == "mojibake"
    doc.refresh_from_db()
    assert doc.DocContent == "<p>’正文</p>"
    assert doc.ver == 2


@pytest.mark.integration
@pytest.mark.django_db
def test_legacy_word_html_can_be_scanned_and_cleaned():
    """模拟 Access blob → doc → HTML 的遗留正文：可扫描，repair 后只剩 C 级。"""
    content = ("<style>p{mso-style:1}</style><p>正文\x01<o:p></o:p>"
               "锟斤拷</p>\ufffd")
    doc = Doc.objects.create(DocTitle="遗留稿", DocContent=content)

    out = io.StringIO()
    call_command("docclean", "scan", "--json", "--min-score", "0",
                 "--ids", str(doc.id), stdout=out)
    rules = set(json.loads(out.getvalue())["rows"][0]["rules"])
    assert {"control_char", "html_residue", "mojibake", "replacement_char"} <= rules

    out = io.StringIO()
    call_command("docclean", "apply", "--ids", str(doc.id), "--mode", "repair",
                 "--commit", "--json", stdout=out)
    assert json.loads(out.getvalue())["changed"] == 1
    doc.refresh_from_db()
    assert doc.DocContent == "<p>正文</p>\ufffd"      # C 级只标记、不自动删
    assert doc.ver == 2


@pytest.mark.unit
def test_docx_zip_residue_is_reported_but_never_cleaned():
    text = "正文 word/styles.xmlPK docProps/core.xml [Content_Types].xmlPK"
    _score, hits = dataclean.analyze_text(text)
    assert "docx_zip_residue" in {hit.code for hit in hits}
    assert dataclean.clean_text(text, "repair") == (text, {})
    # 普通正文提到单个文件名不误报
    normal = "正文提到一个 styles.xml 文档"
    assert "docx_zip_residue" not in {hit.code for hit in dataclean.analyze_text(normal)[1]}


@pytest.mark.integration
@pytest.mark.django_db
def test_scan_flags_docx_zip_residue_and_apply_leaves_it():
    doc = Doc.objects.create(DocTitle="ZIP残片", DocContent="<p>正文 word/document.xmlPK</p>")
    out = io.StringIO()
    call_command("docclean", "scan", "--json", "--min-score", "0",
                 "--ids", str(doc.id), stdout=out)
    row = json.loads(out.getvalue())["rows"][0]
    assert "docx_zip_residue" in row["rules"]

    out = io.StringIO()
    with pytest.raises(SystemExit) as exc:
        call_command("docclean", "apply", "--ids", str(doc.id), "--commit", "--json",
                     stdout=out)
    assert exc.value.code == 2                  # 无改动：C 级只报告
    doc.refresh_from_db()
    assert doc.DocContent == "<p>正文 word/document.xmlPK</p>"
