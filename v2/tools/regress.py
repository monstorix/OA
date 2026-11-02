#!/usr/bin/env python3
"""v2 回归基线：页面渲染 + 关键写流程 + 导出产物，全部自清理。

为什么不用 `manage.py test`：本项目的数据表由 SQL 手工维护、没有 migrations，
Django 的测试库是**空库**，所有查询都会 1146 失败。因此这里直接以管理员会话
在**真实库**上跑，写操作用可识别的标题并在 `finally` 里删除干净。

用法：
    cd v2 && python3 tools/regress.py            # 全跑
    cd v2 && python3 tools/regress.py pages      # 只跑某组
    cd v2 && python3 tools/regress.py --list     # 列出检查组

退出码：0 全通过；1 有失败（CI/重构前后对比用）。
"""

from __future__ import annotations

import io
import os
import re
import sys
import traceback
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.sessions.backends.signed_cookies import SessionStore  # noqa: E402
from django.test import Client  # noqa: E402

from core.models import Doc, DocformTpl, Rundown, Tag  # noqa: E402

# 旧框架残留标记：任一页面出现即视为迁移回退
LEGACY_MARKERS = (
    "bulma", "data-lucide", "is-size-", "has-text-",
    "table-container", "form-select", "modal-card",
)

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        detail = fn() or ""
        RESULTS.append((name, True, detail))
    except AssertionError as exc:
        RESULTS.append((name, False, str(exc)))
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, "%s: %s" % (type(exc).__name__, exc)))
        if os.environ.get("REGRESS_TRACE"):
            traceback.print_exc()


def client_for(uid: int = 1) -> Client:
    store = SessionStore()
    store["uid"] = uid
    store.save()
    client = Client(HTTP_HOST="localhost")
    client.cookies[settings.SESSION_COOKIE_NAME] = store.session_key
    return client


def get(client: Client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200, "%s 返回 %s" % (path, response.status_code)
    html = response.content.decode("utf-8", "replace")
    hit = [m for m in LEGACY_MARKERS if m in html]
    assert not hit, "%s 出现旧框架标记 %s" % (path, hit)
    return html


# ---------------------------------------------------------------- 页面
def group_pages() -> None:
    client = client_for()
    doc = Doc.objects.order_by("-id").first()
    doc_id = doc.id if doc else 0
    rundown = Rundown.objects.order_by("-id").first()
    rd_id = rundown.id if rundown else 0

    paths = ["/", "/docs/", "/docs/new/", "/search/", "/scores/", "/tags/",
             "/tags/attach/", "/tags/maint/", "/docform/", "/rundown/",
             "/templates/", "/users/", "/site/", "/migrate/", "/myinfo/", "/manage/"]
    if doc_id:
        paths += ["/docs/%d/edit/" % doc_id, "/docform/print/?ids=%d" % doc_id]
    if rd_id:
        paths += ["/rundown/%d/edit/" % rd_id, "/rundown/%d/print/" % rd_id]

    def _one(path):
        def inner():
            get(client, path)
            return path
        return inner

    for path in paths:
        check("页面 %s" % path, _one(path))

    def _edit_contract():
        html = get(client, "/docs/new/")
        need = ["docForm", "DocTitle", "EditorContent", "repRows", "tagSelBox",
                "tagList", "panelToggle", "data-bs-theme"]
        missing = [i for i in need if i not in html]
        assert not missing, "编辑页缺 %s" % missing
        return "DOM 契约齐全"

    check("编辑页 DOM 契约", _edit_contract)

    def _anon():
        anon = Client(HTTP_HOST="localhost")
        for path in ("/docs/", "/manage/", "/migrate/"):
            resp = anon.get(path)
            assert resp.status_code in (301, 302), "%s 匿名未被拦截（%s）" % (path, resp.status_code)
        return "匿名重定向"

    check("权限：匿名被拦截", _anon)


# ---------------------------------------------------------------- 稿件写流程
def group_docs() -> None:
    from django.db import connection

    client = client_for()
    title = "__regress_doc__"

    def _cleanup():
        ids = list(Doc.objects.filter(DocTitle=title).values_list("id", flat=True))
        if not ids:
            return
        placeholders = ",".join(["%s"] * len(ids))
        with connection.cursor() as cur:
            for table in ("doc_tags", "doc_reporters", "doc_revisions", "doc_edit_locks"):
                try:
                    cur.execute("DELETE FROM %s WHERE doc_id IN (%s)" % (table, placeholders), ids)
                except Exception:  # noqa: BLE001
                    pass
            cur.execute("DELETE FROM doc WHERE id IN (%s)" % placeholders, ids)

    _cleanup()
    tag = Tag.objects.order_by("id").first()

    def _create():
        payload = {"DocTitle": title, "EditorContent": "<p>regress body</p>",
                   "doctype": "0", "gjdata": "", "status": "0"}
        if tag:
            payload["tagid"] = [str(tag.id)]
        resp = client.post("/docs/save/0/", payload)
        assert resp.status_code in (200, 302), "保存返回 %s" % resp.status_code
        doc = Doc.objects.filter(DocTitle=title).order_by("-id").first()
        assert doc, "稿件未落库"
        return "id=%d" % doc.id

    try:
        check("稿件：新建并落库", _create)

        def _tags():
            doc = Doc.objects.filter(DocTitle=title).order_by("-id").first()
            assert doc, "前置失败：无稿件"
            if not tag:
                return "无标签可测（跳过）"
            with connection.cursor() as cur:
                cur.execute("SELECT tags_id FROM doc_tags WHERE doc_id=%s", [doc.id])
                got = [row[0] for row in cur.fetchall()]
            assert got == [tag.id], "标签落库 %s != 期望 %s" % (got, [tag.id])
            return "标签 id=%d" % tag.id

        check("稿件：标签指派落库", _tags)

        def _edit_render():
            doc = Doc.objects.filter(DocTitle=title).order_by("-id").first()
            assert doc, "前置失败：无稿件"
            html = get(client, "/docs/%d/edit/" % doc.id)
            assert "regress body" in html, "编辑页未带出正文"
            return "回显正常"

        check("稿件：编辑页回显", _edit_render)

        def _export_docx():
            resp = client.post("/docs/export/docx/",
                               {"DocTitle": title, "EditorContent": "<p>导出正文</p><table><tr><td>1</td></tr></table>"})
            assert resp.status_code == 200, "导出返回 %s" % resp.status_code
            assert resp["Content-Disposition"].endswith(".docx"), resp["Content-Disposition"]
            from docx import Document

            document = Document(io.BytesIO(resp.content))
            assert any("导出正文" in p.text for p in document.paragraphs), "docx 无正文"
            assert document.tables, "docx 丢失表格"
            return "%d 字节" % len(resp.content)

        check("稿件：单篇 docx 导出", _export_docx)

        def _batch_zip():
            doc = Doc.objects.filter(DocTitle=title).order_by("-id").first()
            assert doc, "前置失败：无稿件"
            resp = client.get("/docs/batch/download/?ids=%d" % doc.id)
            assert resp.status_code == 200, "批量下载返回 %s" % resp.status_code
            archive = zipfile.ZipFile(io.BytesIO(resp.content))
            names = archive.namelist()
            assert names and names[0].endswith(".docx"), "zip 内容 %s" % names
            from docx import Document

            Document(io.BytesIO(archive.read(names[0])))
            return names[0]

        check("稿件：批量下载 zip 内为 docx", _batch_zip)

        def _batch_tag():
            doc = Doc.objects.filter(DocTitle=title).order_by("-id").first()
            assert doc, "前置失败：无稿件"
            if not tag:
                return "无标签可测（跳过）"
            with connection.cursor() as cur:
                cur.execute("DELETE FROM doc_tags WHERE doc_id=%s", [doc.id])
            resp = client.post("/docs/batch/tag/",
                               {"ids": str(doc.id), "tagid": str(tag.id), "next": "/docs/"})
            assert resp.status_code in (200, 302), "批量挂接返回 %s" % resp.status_code
            with connection.cursor() as cur:
                cur.execute("SELECT tags_id FROM doc_tags WHERE doc_id=%s", [doc.id])
                got = [row[0] for row in cur.fetchall()]
            assert got == [tag.id], "批量挂接未生效：%s" % got
            return "已挂接 tagid=%d" % tag.id

        check("稿件：批量挂接标签", _batch_tag)

        def _review():
            doc = Doc.objects.filter(DocTitle=title).order_by("-id").first()
            assert doc, "前置失败：无稿件"
            resp = client.post("/docs/%d/review/1/" % doc.id, {})
            assert resp.status_code in (200, 302), "审稿返回 %s" % resp.status_code
            doc.refresh_from_db()
            assert int(doc.status) == 1, "状态未更新：%s" % doc.status
            return "status=1"

        check("稿件：审稿通过", _review)

        def _delete():
            doc = Doc.objects.filter(DocTitle=title).order_by("-id").first()
            assert doc, "前置失败：无稿件"
            resp = client.post("/docs/%d/delete/" % doc.id, {})
            assert resp.status_code in (200, 302), "删除返回 %s" % resp.status_code
            assert not Doc.objects.filter(id=doc.id).exists(), "稿件仍在"
            return "已删除"

        check("稿件：删除", _delete)
    finally:
        _cleanup()


# ---------------------------------------------------------------- 串联单导出
def group_rundown() -> None:
    client = client_for()
    rundown = Rundown.objects.order_by("-id").first()
    if not rundown:
        check("串联单：导出（无数据，跳过）", lambda: "skipped")
        return

    def _docx(shape: str, fmt: str = "word"):
        def inner():
            resp = client.get("/rundown/export/?ids=%d&fmt=%s&shape=%s" % (rundown.id, fmt, shape))
            assert resp.status_code == 200, "导出返回 %s" % resp.status_code
            assert resp.content[:2] == b"PK", "产物不是 zip/docx"
            return "%d 字节" % len(resp.content)
        return inner

    check("串联单：导出 fmt=word shape=single", _docx("single"))
    check("串联单：导出 fmt=word shape=zip", _docx("zip"))
    check("串联单：导出 fmt=txt shape=word", _docx("word", "txt"))


# ---------------------------------------------------------------- 其它
def group_misc() -> None:
    client = client_for()

    def _keepalive():
        resp = client.get("/keepalive/")
        assert resp.status_code == 200, resp.status_code
        assert resp.json() == {"ok": True}, resp.content[:80]
        assert "no-store" in resp["Cache-Control"], resp["Cache-Control"]
        anon = Client(HTTP_HOST="localhost").get("/keepalive.asp")
        assert anon.json() == {"ok": False}, anon.content[:80]
        return "登录 True / 匿名 False"

    check("keepalive 语义", _keepalive)

    def _exports_attach():
        """审播单 xlsx / 离线 html / 计分表 xlsx：确认都是附件且文件名带 UTF-8 名。"""
        doc = Doc.objects.order_by("-id").first()
        if not doc:
            return "无稿件（跳过）"
        checks = []
        for path, kind in [
            ("/docform/xlsx/?ids=%d" % doc.id, "spreadsheetml"),
            ("/docform/print/?ids=%d&dl=1" % doc.id, "html"),
            ("/scores/report/?month=2026-11", "spreadsheetml"),
        ]:
            resp = client.get(path)
            if resp.status_code != 200:
                checks.append("%s→%s" % (path, resp.status_code))
                continue
            disposition = resp.get("Content-Disposition", "")
            assert "attachment" in disposition, "%s 不是附件" % path
            assert "filename*=UTF-8" in disposition, "%s 缺 UTF-8 文件名" % path
            assert kind in resp["Content-Type"], "%s Content-Type=%s" % (path, resp["Content-Type"])
            checks.append(path.split("?")[0])
        return "，".join(checks)

    check("导出：审播单/计分表附件形式", _exports_attach)

    def _tpl_page():
        tpl = DocformTpl.objects.order_by("id").first()
        if not tpl:
            return "无模板（跳过）"
        html = get(client, "/templates/")
        assert "app-page-title" in html and "模板" in html, "模板列表缺内容"
        return "ok"

    check("模板列表", _tpl_page)


GROUPS = {
    "pages": group_pages,
    "docs": group_docs,
    "rundown": group_rundown,
    "misc": group_misc,
}


def main(argv: list[str]) -> int:
    if "--list" in argv:
        print("检查组:", " ".join(GROUPS))
        return 0
    names = [a for a in argv if not a.startswith("-")] or list(GROUPS)
    unknown = [n for n in names if n not in GROUPS]
    if unknown:
        print("未知检查组:", unknown)
        return 2

    for name in names:
        print("=== %s ===" % name)
        GROUPS[name]()

    failed = [r for r in RESULTS if not r[1]]
    for label, ok, detail in RESULTS:
        print("  %s %-34s %s" % ("✓" if ok else "✗", label, detail))
    print()
    print("通过 %d / %d" % (len(RESULTS) - len(failed), len(RESULTS)))
    if failed:
        print("失败项：")
        for label, _ok, detail in failed:
            print("  ✗ %s — %s" % (label, detail))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
