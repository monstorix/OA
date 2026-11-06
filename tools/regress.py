#!/usr/bin/env python3
"""v2 回归基线：页面渲染 + 关键写流程 + 导出产物，全部自清理。

为什么不用 `manage.py test`：回归要覆盖真实业务数据（列表、检索、导出），
而 Django 测试库是空库；因此这里直接以管理员会话在**真实库**上跑，
写操作用可识别的标题并在 `finally` 里删除干净。

会话账号：默认自动找 admin 组账号（生产管理员 ID 通常不是 1）；
也可用 `REGRESS_UID=<账号ID>` 显式指定，避免整批页面 302 到登录页。

用法：
    cd <仓库根> && python3 tools/regress.py            # 全跑
    cd <仓库根> && python3 tools/regress.py pages      # 只跑某组
    cd <仓库根> && python3 tools/regress.py --list     # 列出检查组
    cd <仓库根> && python3 tools/regress.py -v         # 逐项输出 + 耗时
    REGRESS_UID=1000001 python3 tools/regress.py       # 指定生产管理员

    # 生产已切 PG：同一套回归走 PG settings
    REGRESS_SETTINGS=oa.settings_postgres \
    OA_DEBUG=0 OA_PG_CONFIG=/srv/www/nptvdoc/config/postgres.toml \
    REGRESS_UID=<管理员ID> python3 tools/regress.py -v

逐项模式也可用环境变量 REGRESS_VERBOSE=1；REGRESS_TIMEOUT=120 可给
每个 check 设置超时（秒），超时记为失败并关闭连接，避免整批挂死。

退出码：0 全通过；1 有失败（CI/重构前后对比用）。
"""

from __future__ import annotations

import io
import os
import re
import sys
import time
import traceback
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tools._env import load_dotenv  # noqa: E402

load_dotenv(os.path.join(ROOT, ".env"))
# 生产已切 PG：用 REGRESS_SETTINGS=oa.settings_postgres 跑同一套回归。
# 显式变量必须在 load_dotenv 之后覆盖 .env 里的默认 settings。
if os.environ.get("REGRESS_SETTINGS", "").strip():
    os.environ["DJANGO_SETTINGS_MODULE"] = os.environ["REGRESS_SETTINGS"].strip()
else:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.sessions.backends.signed_cookies import SessionStore  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import Client  # noqa: E402

from core.models import Doc, DocformTpl, Rundown, RundownItem, RundownTpl, Tag  # noqa: E402


from tools.target_user import admin_uid  # noqa: E402

ADMIN_UID = admin_uid()


# 旧框架残留标记：任一页面出现即视为迁移回退
LEGACY_MARKERS = (
    "bulma", "data-lucide", "is-size-", "has-text-",
    "table-container", "form-select", "modal-card",
)

RESULTS: list[tuple[str, bool, str]] = []

# 运行中逐项输出；生产常用管道/重定向，必须显式 flush，否则看起来像卡住。
VERBOSE = os.environ.get("REGRESS_VERBOSE", "").strip().lower() in (
    "1", "true", "yes", "on")
try:
    CHECK_TIMEOUT = max(0, int(os.environ.get("REGRESS_TIMEOUT", "0") or 0))
except ValueError:
    CHECK_TIMEOUT = 0


def _emit(message: str) -> None:
    print(message, flush=True)


def progress(message: str) -> None:
    """只在 -v / REGRESS_VERBOSE 下输出；用于 check 之前的长准备动作。"""
    if VERBOSE:
        _emit("  · %s" % message)


def _force_close_db() -> None:
    """超时打断在途查询后，直接丢弃底层连接。

    普通 `connection.close()` 在 psycopg 连接处于 ACTIVE 时可能再抛
    “can't change autocommit now”，导致后续 check 全部 “another command
    is already in progress”。这里先 cancel/close 底层连接，再把 Django
    包装器重置为空，下一次查询自然重连。
    """
    try:
        from django.db import connection
    except Exception:  # noqa: BLE001
        return
    raw = getattr(connection, "connection", None)
    if raw is not None:
        try:
            raw.cancel()
        except Exception:  # noqa: BLE001
            pass
        try:
            raw.close()
        except Exception:  # noqa: BLE001
            pass
    connection.connection = None
    connection.closed_in_transaction = False
    connection.needs_rollback = False
    connection.in_atomic_block = False
    connection.atomic_blocks = []
    connection.run_on_commit = []


def check(name: str, fn) -> None:
    if VERBOSE:
        _emit("  … %s" % name)
    started = time.monotonic()
    armed = False
    old_handler = None
    timeout_hit = {"value": False}
    if CHECK_TIMEOUT and hasattr(__import__("signal"), "SIGALRM"):
        import signal

        def _on_timeout(_signum, _frame):
            timeout_hit["value"] = True
            raise TimeoutError("检查超时（%ss）" % CHECK_TIMEOUT)

        old_handler = signal.signal(signal.SIGALRM, _on_timeout)
        signal.alarm(CHECK_TIMEOUT)
        armed = True
    try:
        detail = fn() or ""
        RESULTS.append((name, True, detail))
    except AssertionError as exc:
        RESULTS.append((name, False, str(exc)))
        if VERBOSE:
            _emit("  ✗ %-34s %s" % (name, exc))
    except TimeoutError as exc:
        RESULTS.append((name, False, str(exc)))
        if VERBOSE:
            _emit("  ✗ %-34s %s" % (name, exc))
        if os.environ.get("REGRESS_TRACE"):
            traceback.print_exc()
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, "%s: %s" % (type(exc).__name__, exc)))
        if VERBOSE:
            _emit("  ✗ %-34s %s: %s" % (name, type(exc).__name__, exc))
        if os.environ.get("REGRESS_TRACE"):
            traceback.print_exc()
    finally:
        if armed:
            import signal

            signal.alarm(0)
            signal.signal(signal.SIGALRM, old_handler)
        if timeout_hit["value"]:
            # 测试自身的 finally 可能又碰到 ACTIVE 连接并抛 ProgrammingError，
            # 掩盖原始 TimeoutError；只要标记命中，就强制重连。
            _force_close_db()
    if VERBOSE:
        ok, detail = RESULTS[-1][1], RESULTS[-1][2]
        if ok:
            _emit("  ✓ %-34s %s（%.2fs）" % (name, detail, time.monotonic() - started))


def client_for(uid: int | None = None) -> Client:
    uid = ADMIN_UID if uid is None else int(uid)
    if not uid:
        raise RuntimeError("没有可用账号：请设 REGRESS_UID=<管理员账号ID>")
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

    paths = ["/docs/", "/docs/new/", "/search/", "/scores/", "/tags/",
             "/tags/attach/", "/tags/maint/", "/docform/", "/rundown/",
             "/templates/", "/users/", "/site/", "/migrate/", "/myinfo/", "/manage/",
             "/docs/recycle/", "/docs/archive/"]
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

    def _home_redirect():
        """沿用旧站习惯：登录后直接进稿件库（不再有基础状态占位页）。"""
        resp = client.get("/", follow=False)
        assert resp.status_code == 302, "首页应 302，实际 %s" % resp.status_code
        assert resp["Location"].startswith("/docs/"), resp["Location"]
        return "302 → /docs/"

    check("首页：直接进稿件库", _home_redirect)

    def _subnav():
        """两级导航：主栏存在、组内子栏存在且当前项标记 aria-current。"""
        html = get(client, "/docs/")
        assert 'app-nav-top' in html, "缺少一级主栏"
        assert 'app-subnav' in html, "缺少组内子栏"
        assert 'aria-current="page"' in html, "当前项未标记"
        assert html.count('app-subnav-list') == 1, "子栏结构异常"
        # 跨组页面：子栏应换成该组的项
        html2 = get(client, "/users/")
        assert "账号管理" in html2, "系统管理组子栏缺失"
        return "主栏 + 子栏"

    check("导航：一级主栏 + 组内子栏", _subnav)

    def _search_hero():
        """检索页：主搜索框 + 高级筛选折叠 + 已生效条件摘要。"""
        empty = get(client, "/search/")
        assert "app-search-hero" in empty, "缺少主搜索区"
        assert 'id="advFilters"' in empty, "缺少高级筛选折叠区"
        assert "collapse show" not in empty, "无条件时不应默认展开"
        filled = get(client, "/search/?q=1&keyword=x&docType=1")
        assert "collapse show" in filled, "有高级条件时应默认展开"
        assert "badge badge-subtle theme-secondary" in filled, "缺少已生效条件摘要"
        assert "平台：新媒" in filled, "摘要未反映平台条件"
        return "折叠/展开/摘要均正确"

    check("检索页：主搜索框与折叠筛选", _search_hero)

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

    def _footer():
        """页脚：短页也要有一条状态条（版号 + 出口），打印页不得带。"""
        html = get(client, "/docs/")
        assert 'class="app-footer' in html, "缺少页脚"
        assert "v%s" % settings.APP_VERSION in html, "页脚缺版本号"
        if doc_id:
            printed = client.get("/docform/print/?ids=%d" % doc_id).content.decode("utf-8", "replace")
            assert "app-footer" not in printed, "打印页不应包含页脚"
        return "v%s" % settings.APP_VERSION

    check("页脚：状态条与版本号", _footer)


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

        def _rev_panel():
            """有修订记录时编辑页必须能渲染（曾因常量被误删导致 500）。"""
            from datetime import datetime as _dt

            from core.models import DocRevision

            doc = Doc.objects.filter(DocTitle=title).order_by("-id").first()
            assert doc, "前置失败：无稿件"
            DocRevision.objects.filter(doc_id=doc.id).delete()
            DocRevision.objects.create(
                doc_id=doc.id, ver=1, editor_id=ADMIN_UID, editor_name="__regress__",
                edit_time=_dt.now(), diff_html="I\x1f回归新增行", content="",
            )
            try:
                html = get(client, "/docs/%d/edit/" % doc.id)
            finally:
                DocRevision.objects.filter(doc_id=doc.id).delete()
            assert "revModal" in html, "修订浮层未渲染"
            assert "修改记录" in html, "修订标题缺失"
            return "浮层已渲染"

        check("稿件：修订记录浮层渲染", _rev_panel)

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
            # 软删除语义：列表不可见（deleted_at 非空被过滤），回收站可查
            doc.refresh_from_db()
            assert doc.deleted_at is not None, "删除后未进入回收站"
            resp = client.get("/docs/")
            assert title not in resp.content.decode("utf-8", "replace"), "软删稿仍出现在列表"
            return "已进回收站"

        check("稿件：删除", _delete)
    finally:
        _cleanup()


# ---------------------------------------------------------------- 双账号协作
def group_collab() -> None:
    """双账号协作：编辑软锁提示 + 乐观锁冲突对照 + 覆盖保存 + 锁释放。

    单人保存只走「版本自增」那条路；锁提示与冲突分支**只有第二个账号在场时才会触发**，
    所以这组用两个独立签名会话跑。历史上这类分支失效也是无声的（页面照样 200）。
    """
    from django.db import connection

    from core import rbac
    from core.models import DocRevision, OAUser

    candidates = list(OAUser.objects.exclude(id=ADMIN_UID).order_by("id"))
    other = next((u for u in candidates if rbac.has_perm(u, "docs.edit.any")), None)
    if other is None and candidates:
        other = candidates[0]
    if other is None:
        check("协作：双账号（库里只有一个用户，跳过）", lambda: "skipped")
        return

    a = client_for()          # 管理员
    b = client_for(other.id)  # 另一账号
    title = "__regress_collab__"

    def _cleanup():
        ids = list(Doc.objects.filter(DocTitle__startswith=title).values_list("id", flat=True))
        if not ids:
            return
        marks = ",".join(["%s"] * len(ids))
        with connection.cursor() as cur:
            for table in ("doc_tags", "doc_reporters", "doc_revisions", "doc_edit_locks"):
                try:
                    cur.execute("DELETE FROM %s WHERE doc_id IN (%s)" % (table, marks), ids)
                except Exception:  # noqa: BLE001
                    pass
            cur.execute("DELETE FROM doc WHERE id IN (%s)" % marks, ids)

    def _doc():
        doc = Doc.objects.filter(DocTitle__startswith=title).order_by("-id").first()
        assert doc, "前置失败：协作稿件不存在"
        return doc

    _cleanup()
    try:
        def _create():
            resp = a.post("/docs/save/0/", {"DocTitle": title, "EditorContent": "<p>初版</p>",
                                            "doctype": "0", "gjdata": "", "status": "0"})
            assert resp.status_code in (200, 302), "保存返回 %s" % resp.status_code
            doc = _doc()
            assert int(doc.ver) == 1, "新稿版本应为 1，实际 %s" % doc.ver
            return "id=%d ver=%s" % (doc.id, doc.ver)

        check("协作：新建稿件", _create)

        def _locks():
            url = "/docs/%d/edit-lock/" % _doc().id
            first = a.get(url + "?act=hb")
            assert first.status_code == 200, "心跳返回 %s" % first.status_code
            assert first.json()["others"] == [], "首个用户不该看到他人锁：%s" % first.json()
            seen_by_b = [o["name"] for o in b.get(url + "?act=hb").json()["others"]]
            assert seen_by_b == ["admin"], "第二账号未看到他人锁：%s" % seen_by_b
            seen_by_a = [o["name"] for o in a.get(url + "?act=hb").json()["others"]]
            assert seen_by_a == [other.username], "第一账号未看到对方锁：%s" % seen_by_a
            return "双向可见（admin ↔ %s）" % other.username

        check("协作：编辑锁双向可见", _locks)

        def _banner():
            html = get(a, "/docs/%d/edit/" % _doc().id)
            assert 'id="editLockBanner"' in html, "编辑页未渲染他人编辑横幅"
            assert "%s 正在编辑" % other.username in html, "横幅未带出编辑者名"
            return "提示 %s" % other.username

        check("协作：编辑页他人编辑提示", _banner)

        def _stale_save():
            doc = _doc()
            resp = a.post("/docs/save/%d/" % doc.id,
                          {"DocTitle": title, "EditorContent": "<p>A 的版本</p>",
                           "baseVer": "1", "doctype": "0", "gjdata": "", "status": "0"})
            assert resp.status_code in (200, 302), "A 保存返回 %s" % resp.status_code
            doc.refresh_from_db()
            assert int(doc.ver) == 2, "A 保存后版本应为 2，实际 %s" % doc.ver

            resp = b.post("/docs/save/%d/" % doc.id,
                          {"DocTitle": title + "B", "EditorContent": "<p>B 的版本</p>",
                           "baseVer": "1", "doctype": "0", "gjdata": "", "status": "0"})
            html = resp.content.decode("utf-8", "replace")
            assert resp.status_code == 200, "冲突页返回 %s" % resp.status_code
            assert "保存冲突" in html, "未渲染冲突页"
            assert "以我的版本为准覆盖保存" in html, "冲突页缺少覆盖按钮"
            assert title + "B" in html, "冲突页未回显我方标题"
            doc.refresh_from_db()
            assert int(doc.ver) == 2, "冲突时不该写库，版本被改成 %s" % doc.ver
            assert "A 的版本" in (doc.DocContent or ""), "冲突时正文被覆盖：%s" % doc.DocContent
            return "过期保存被拦下（v2 未动）"

        check("协作：过期保存进入冲突页", _stale_save)

        def _force_save():
            doc = _doc()
            before = int(doc.ver)
            resp = b.post("/docs/save/%d/" % doc.id,
                          {"DocTitle": title + "B", "EditorContent": "<p>B 的版本</p>",
                           "baseVer": str(before), "forceVer": str(before),
                           "RevDiff": "I\x1fB 的版本",
                           "doctype": "0", "gjdata": "", "status": "0"})
            assert resp.status_code == 302, "覆盖保存返回 %s" % resp.status_code
            doc.refresh_from_db()
            assert int(doc.ver) == before + 1, "覆盖后版本应为 %d，实际 %s" % (before + 1, doc.ver)
            assert "B 的版本" in (doc.DocContent or ""), "覆盖后正文未更新"
            revisions = DocRevision.objects.filter(doc_id=doc.id).count()
            assert revisions >= 1, "覆盖保存未写修订记录"
            return "v%d → v%d，修订 %d 条" % (before, before + 1, revisions)

        check("协作：覆盖保存并留修订", _force_save)

        def _locks_released():
            doc = _doc()
            with connection.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM doc_edit_locks WHERE doc_id=%s", [doc.id])
                left = cur.fetchone()[0]
            assert left == 0, "保存后仍有 %d 条编辑锁未释放" % left
            return "无残留锁"

        check("协作：保存后释放自己的锁", _locks_released)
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


# ---------------------------------------------------------------- 串联单写流程
def group_rundown_write() -> None:
    """新建 → 改字段 → 应用栏目 → 加条目 → 存条目 → 快速编辑 → 排序 → 加稿件 → 删除。"""
    from datetime import date as _date

    client = client_for()
    marker = "__regress_rd__"
    box = {"id": 0}

    def _cleanup():
        for rd in Rundown.objects.filter(title__startswith=marker):
            RundownItem.objects.filter(rundown_id=rd.id).delete()
            rd.delete()

    _cleanup()

    def _create():
        resp = client.post("/rundown/create/", {
            "rdate": _date.today().isoformat(), "title": marker, "remark": "回归",
            "tpl_id": "0", "colname": "回归栏目",
        })
        assert resp.status_code in (200, 302), "新建返回 %s" % resp.status_code
        rd = Rundown.objects.filter(title__startswith=marker).order_by("-id").first()
        assert rd, "串联单未落库"
        box["id"] = rd.id
        return "id=%d" % rd.id

    try:
        check("串联单：新建", _create)

        def _meta():
            resp = client.post("/rundown/%d/meta/" % box["id"], {
                "title": marker + "改", "remark": "回归2", "tpl_id": "0", "colname": "回归栏目",
            })
            assert resp.status_code in (200, 302), "整单字段返回 %s" % resp.status_code
            rd = Rundown.objects.get(pk=box["id"])
            assert rd.title == marker + "改", "标题未更新：%s" % rd.title
            return rd.title

        check("串联单：整单字段保存", _meta)

        def _apply_col():
            resp = client.post("/rundown/%d/apply-col/" % box["id"], {"colname": "回归新栏目"})
            assert resp.status_code in (200, 302), "应用栏目返回 %s" % resp.status_code
            return "ok"

        check("串联单：整单应用栏目", _apply_col)

        def _add_item():
            resp = client.post("/rundown/%d/items/add/" % box["id"], {
                "colname": "回归条目栏目", "title": "回归条目", "reporter": "记者",
                "duration": "1:30", "source": "来源", "remark": "",
            })
            assert resp.status_code in (200, 302), "加条目返回 %s" % resp.status_code
            items = list(RundownItem.objects.filter(rundown_id=box["id"]))
            assert len(items) == 1, "条目数 %d" % len(items)
            assert items[0].duration in ("1:30", "01:30"), "时长未归一：%s" % items[0].duration
            return "时长=%s" % items[0].duration

        check("串联单：加条目（时长归一）", _add_item)

        def _save_items():
            item = RundownItem.objects.filter(rundown_id=box["id"]).first()
            key = "rn_%d_" % item.id
            payload = {
                "rowOrder": str(item.id),
                key + "col": "回归栏目2", key + "title": "条目改名", key + "rep": "记者乙",
                key + "dur": "2分5秒", key + "src": "来源乙", key + "rem": "",
            }
            resp = client.post("/rundown/%d/items/save/" % box["id"], payload)
            assert resp.status_code in (200, 302), "存条目返回 %s" % resp.status_code
            item.refresh_from_db()
            assert item.title == "条目改名", "标题未更新：%s" % item.title
            assert item.duration == "2:05", "时长换算错：%s" % item.duration
            return "2分5秒→%s" % item.duration

        check("串联单：条目批量保存", _save_items)

        def _quick_edit():
            item = RundownItem.objects.filter(rundown_id=box["id"]).first()
            resp = client.post("/rundown/%d/items/quick-edit/" % box["id"], {
                "n": "1", "i0": str(item.id),
                "c0": "快速栏目", "t0": "快速改名", "r0": "记者丙",
                "d0": "3:10", "s0": "快速来源", "m0": "",
            })
            assert resp.status_code == 200, "快速编辑返回 %s" % resp.status_code
            body = resp.json()
            assert body.get("ok") is True, body
            item.refresh_from_db()
            assert item.title == "快速改名", "快速编辑未生效：%s" % item.title
            return "ok"

        check("串联单：打印页快速编辑", _quick_edit)

        def _move():
            item = RundownItem.objects.filter(rundown_id=box["id"]).first()
            resp = client.post("/rundown/%d/items/%d/move/down/" % (box["id"], item.id), {})
            assert resp.status_code in (200, 302), "排序返回 %s" % resp.status_code
            return "ok"

        check("串联单：条目排序", _move)

        def _add_doc():
            doc = Doc.objects.order_by("-id").first()
            if not doc:
                return "无稿件（跳过）"
            before = RundownItem.objects.filter(rundown_id=box["id"]).count()
            resp = client.post("/rundown/%d/items/add-doc/" % box["id"], {"doc_id": str(doc.id)})
            assert resp.status_code in (200, 302), "加稿件返回 %s" % resp.status_code
            after = RundownItem.objects.filter(rundown_id=box["id"]).count()
            assert after == before + 1, "条目数 %d → %d" % (before, after)
            return "doc_id=%d" % doc.id

        check("串联单：从稿件加入条目", _add_doc)

        def _append():
            doc = Doc.objects.order_by("-id").first()
            if not doc:
                return "无稿件（跳过）"
            resp = client.post("/rundown/append-docs/", {"rd": str(box["id"]), "ids": str(doc.id)})
            assert resp.status_code in (200, 302), "追加稿件返回 %s" % resp.status_code
            return "ok"

        check("串联单：批量追加稿件", _append)

        def _picker():
            for path in ("/rundown/pick/?rd=%d" % box["id"], "/rundown/options/"):
                resp = client.get(path)
                assert resp.status_code == 200, "%s 返回 %s" % (path, resp.status_code)
            return "pick/options 200"

        check("串联单：挑稿与选项接口", _picker)

        def _delete_item():
            item = RundownItem.objects.filter(rundown_id=box["id"]).first()
            before = RundownItem.objects.filter(rundown_id=box["id"]).count()
            resp = client.post("/rundown/%d/items/%d/delete/" % (box["id"], item.id), {})
            assert resp.status_code in (200, 302), "删条目返回 %s" % resp.status_code
            after = RundownItem.objects.filter(rundown_id=box["id"]).count()
            assert after == before - 1, "条目数 %d → %d" % (before, after)
            return "ok"

        check("串联单：删除条目", _delete_item)

        def _delete_rd():
            resp = client.post("/rundown/%d/delete/" % box["id"], {})
            assert resp.status_code in (200, 302), "删串联单返回 %s" % resp.status_code
            assert not Rundown.objects.filter(pk=box["id"]).exists(), "串联单仍在"
            return "已删除"

        check("串联单：删除整单", _delete_rd)
    finally:
        _cleanup()


# ---------------------------------------------------------------- 公共函数与分页
def group_common() -> None:
    """`core.common` 的契约（原 7 份重复实现的合并点）+ 越界翻页不 500。"""
    from core import common

    def _password():
        assert common.password_error("Ab1!xyz") == "密码必须为 8-64 位", "短口令未拦截"
        assert common.password_error("A" * 65) == "密码必须为 8-64 位", "超长口令未拦截"
        assert common.password_error("aaaaaaaa") == "密码不能是重复的同一字符", "全同字符未拦截"
        assert common.password_error("12345678") == "密码过于常见，请更换更复杂的密码", "弱口令未拦截"
        assert common.password_error("Ab1!xyz9", "Ab1!xya") == "两次输入的密码不一致", "不一致未拦截"
        assert common.password_error("Ab1!xyz9", " Ab1!xyz9 ") == "", "前后空格应被容忍"
        assert common.password_error("Ab1!xyz9") == "", "单参数（改密场景）应通过"
        return "7 种情形"

    check("公共：口令校验", _password)

    def _username():
        assert common.username_error("") == "用户名不能为空"
        assert common.username_error("a" * 21) == "用户名不能超过 20 字"
        assert common.username_error("bad\nname") == "用户名不能包含换行或控制字符"
        assert common.username_error("张三") == ""
        return "4 种情形"

    check("公共：用户名校验", _username)

    def _prefix():
        got = common.prefix_text("{platform}{type}{col}标题", "央视", "消息", "要闻、财经")
        assert got == "【央视】【消息】【要闻】【财经】标题", got
        assert common.prefix_text("", "央视", "", "") == "", "空模板应返回空串"
        assert common.prefix_text("{platform}x", "", "", "") == "x", "空平台不留残留括号"
        return got

    check("公共：标题前缀模板", _prefix)

    def _short_time():
        from core.doclist import short_datetime

        assert short_datetime("2026-09-24 20:00:00") == "09-24 20:00"
        assert short_datetime("2026-09-24") == "09-24"
        assert short_datetime("") == ""
        return "09-24 20:00 / 09-24"

    check("公共：列表时间简写", _short_time)

    def _paging_helpers():
        assert common.total_pages_of(0) == 1, "空结果应为 1 页"
        assert common.total_pages_of(20) == 1
        assert common.total_pages_of(21) == 2
        assert common.total_pages_of(60, 30) == 2
        assert common.clamp_page("999", 3) == 3, "超大页码应夹到末页"
        assert common.clamp_page("0", 3) == 1, "0 应夹到首页"
        assert common.clamp_page("abc", 3) == 1, "非法页码回落首页"
        assert len(common.page_slice(list(range(100)), 2, 30)) == 30
        assert common.page_slice(list(range(100)), 2, 30)[0] == 30
        assert common.page_slice(list(range(5)), 9, 30) == [], "越界页应返回空"
        # 新入口（Django Paginator）：边界语义必须与旧助手一致，
        # 尤其是 0/非法页 → 首页（Paginator.get_page(0) 会夹到末页，已归一）
        rows = list(range(1, 46))
        items, page, pages, total = common.paginate(rows, "2", 20)
        assert (page, pages, total, len(items), items[0]) == (2, 3, 45, 20, 21), "第二页不符"
        items, page, pages, _ = common.paginate(rows, "0", 20)
        assert page == 1, "0 应回首页"
        items, page, pages, _ = common.paginate(rows, "abc", 20)
        assert page == 1, "非法页码应回首页"
        items, page, pages, _ = common.paginate(rows, "99", 20)
        assert (page, len(items)) == (3, 5), "越界页应夹到末页"
        items, page, pages, total = common.paginate([], "5", 20)
        assert (page, pages, total, items) == (1, 1, 0, []), "空结果应为 1 页 0 条"
        return "3 个旧助手 + paginate 边界"

    check("公共：分页助手", _paging_helpers)

    def _user_form():
        """Forms 试点：用户新建的校验与文案（与迁移前一致）。"""
        from core import rbac as _rbac
        from core.forms import UserCreateForm

        groups = [{"key": k} for k in _rbac.load_config()["groups"]]

        def err(**kw):
            data = {"username": "__ft__", "password": "Abcdef12",
                    "password2": "Abcdef12", "group": "reporter"}
            data.update(kw)
            form = UserCreateForm(data, groups=groups)
            return form.is_valid(), form.first_error

        assert err(username="  ")[1] == "用户名不能为空", "空用户名文案不符"
        assert err(username="admin")[1] == "该用户名已存在，请换一个", "重名未拦截"
        assert err(password="abc", password2="abc")[1] == "密码必须为 8-64 位", "弱口令未拦截"
        assert err(password2="Abcdef13")[1] == "两次输入的密码不一致", "不一致未拦截"
        assert err(group="nope")[1] == "身份组无效", "非法组未拦截"
        ok, msg = err(username="__ft_ok__")
        assert ok and msg == "", "合法输入被误拒：%s" % msg
        return "空值/重名/弱口令/不一致/非法组/合法"

    check("公共：Forms 试点（用户新建）", _user_form)

    def _paging_pages():
        client = client_for()
        for path in ("/docs/?iPageNum=999", "/tags/?page=999", "/users/?page=999",
                     "/search/?kw=a&iPageNum=999", "/rundown/?rd=2026-11-02"):
            resp = client.get(path)
            assert resp.status_code == 200, "%s 返回 %s" % (path, resp.status_code)
        return "5 个入口"

    check("页面：越界页码不 500", _paging_pages)


# ---------------------------------------------------------------- 存储池 / 回收站 / 富文本清洗
def group_storage() -> None:
    """回收站、存储池、正文清洗（HTML 白名单）。"""
    from datetime import datetime as _dt

    from django.db import connection

    from core import doclist, htmlsan
    from core.common import to_int
    from core.models import Doc, DocRevision, OAUser, SiteSetting
    from core.search_index import tokens_of

    client = client_for()
    marker = "__regress_storage__"

    from core.models import DocPoolLog as _PoolLog

    _log_start = _PoolLog.objects.order_by("-id").values_list("id", flat=True).first() or 0

    def _cleanup():
        ids = list(Doc.objects.filter(DocTitle__startswith=marker).values_list("id", flat=True))
        if not ids:
            return
        marks = ",".join(["%s"] * len(ids))
        with connection.cursor() as cur:
            for table in ("doc_tags", "doc_reporters", "doc_revisions", "doc_edit_locks"):
                try:
                    cur.execute("DELETE FROM %s WHERE doc_id IN (%s)" % (table, marks), ids)
                except Exception:  # noqa: BLE001
                    pass
            cur.execute("DELETE FROM doc WHERE id IN (%s)" % marks, ids)

    _cleanup()

    def _sanitizer():
        cases = [
            ("<p>hi</p><script>alert(1)</script>", "<p>hi</p>"),
            ("<img src=x onerror=alert(1)>", "<img>"),
            ('<a href="javascript:alert(1)">x</a>', "<a>x</a>"),
            ('<p style="background:url(http://evil)">x</p>', "<p>x</p>"),
            ('<iframe src="//evil"></iframe><p>ok</p>', "<p>ok</p>"),
        ]
        for raw, want in cases:
            got = htmlsan.clean(raw)
            assert got == want, "清洗结果不符：%r -> %r（预期 %r）" % (raw, got, want)
        keep = '<p style="text-align:center"><strong>标题</strong><a href="https://x" target="_blank">链</a></p>'
        kept = htmlsan.clean(keep)
        assert "<strong>" in kept and "text-align:center" in kept and "rel=\"noopener" in kept
        return "5 类危险输入被剔除，排版保留"

    check("正文清洗：脚本/事件/伪协议", _sanitizer)

    def _preview_xss():
        doc = Doc.objects.create(
            DocTitle=marker + " xss",
            DocContent='<p>ok</p><script>alert(1)</script><img src=x onerror=alert(1)>',
            Reporter=ADMIN_UID, type=0, status=0, ver=1, DocData=_dt.now(),
        )
        try:
            html = get(client, "/docs/%d/preview/" % doc.id)
            assert "<script" not in html.lower(), "预览页仍输出 <script"
            assert "onerror" not in html.lower(), "预览页仍输出事件属性"
            assert "ok" in html, "正常正文被误删"
        finally:
            Doc.objects.filter(pk=doc.id).delete()
        return "预览页已过滤脚本与事件属性"

    check("正文清洗：预览页不再输出脚本", _preview_xss)

    def _save_sanitized():
        doc = Doc.objects.create(
            DocTitle=marker + " save", DocContent="<p>base</p>",
            Reporter=ADMIN_UID, type=0, status=0, ver=1, DocData=_dt.now(),
        )
        try:
            resp = client.post("/docs/save/%d/" % doc.id, {
                "DocTitle": marker + " save",
                "EditorContent": '<p>正文</p><script>alert(1)</script>',
                "baseVer": "1", "gjdata": "", "doctype": "0",
            })
            assert resp.status_code in (302, 200), resp.status_code
            stored = Doc.objects.filter(pk=doc.id).values_list("DocContent", flat=True).first() or ""
            assert "<script" not in stored.lower(), "入库内容未清洗：%r" % stored[:60]
            assert "正文" in stored, "正常正文丢了"
        finally:
            Doc.objects.filter(pk=doc.id).delete()
        return "保存链路已清洗"

    check("正文清洗：入库前清洗", _save_sanitized)

    def _archive_pages():
        for url in ("/docs/archive/", "/docs/recycle/"):
            resp = client.get(url)
            assert resp.status_code == 200, "%s 返回 %s" % (url, resp.status_code)

        # 记者口径：总览表本身就是多选名单；两种口径不应同时铺开
        html = get(client, "/docs/archive/")
        assert 'id="archiveForm"' in html, "记者口径缺少多选表"
        assert 'id="blockDate"' not in html, "两种口径同时出现，页面又乱了"
        assert 'name="reporters"' in html, "多选表缺少 reporters 字段"
        # 批量操作与「纳入查询」开关都必须提交到 apply 端点（漏 action 会静默无反应）
        assert html.count("/docs/archive/apply/") >= 2, "批量操作或开关表单缺少 action"

        # 日期口径：同一区块替换成日期表单，查询命中后才出现执行条
        html = get(client, "/docs/archive/?mode=date&from=2026-01-01&to=2026-12-31")
        assert 'id="blockDate"' in html and 'id="archiveForm"' not in html, \
            "日期口径未替换记者多选表"
        assert "命中" in html, "日期口径没有给出命中数"
        assert "热区" in html and "冷备" in html, "日期命中缺少热区/冷备拆分"
        assert "/docs/archive/apply/" in html, "日期口径缺少执行表单"

        # 记者搜索：命中回显条件，无命中给空态（而不是 404 或整表照列）
        rid = (Doc.objects.exclude(Reporter__isnull=True)
               .values_list("Reporter", flat=True).first())
        if rid:
            name = OAUser.objects.filter(id=rid).values_list("username", flat=True).first() or ""
            if name:
                resp = client.get("/docs/archive/", {"mode": "reporter", "kw": name})
                assert resp.status_code == 200, resp.status_code
                body = resp.content.decode("utf-8", "replace")
                assert ("记者：%s" % name) in body, "搜索条件未回显"
                resp = client.get("/docs/archive/", {"mode": "reporter", "kw": "__no_such__"})
                assert "没有匹配" in resp.content.decode("utf-8", "replace"), "无命中时缺空态"
        return "两种口径各自单面呈现，搜索与空态正常"

    check("存储池：页面与口径切换", _archive_pages)

    def _archive_validation():
        resp = client.post("/docs/archive/apply/",
                           {"mode": "reporter", "action": "archive"}, follow=True)
        assert "未选择记者" in resp.content.decode("utf-8", "replace"), "空选择没有提示"
        resp = client.post("/docs/archive/apply/",
                           {"mode": "date", "from": "bad", "action": "archive"}, follow=True)
        assert "格式不正确" in resp.content.decode("utf-8", "replace"), "非法日期没有提示"
        return "空选择/非法日期都有原因提示"

    check("存储池：无效条件有提示", _archive_validation)

    def _archive_flow():
        """端到端：归档→列表/检索隐藏→纳入查询后可见→还原。"""
        # 用 2099 年独占日期，避免按日期归档时把生产历史稿一起改 pool。
        day = _dt(2099, 12, 29, 8, 0)
        title = marker + " archived"
        doc = Doc.objects.create(
            DocTitle=title, DocContent="<p>冷备</p>",
            Reporter=ADMIN_UID, type=0, status=0, ver=1, DocData=day, gjdata=day,
        )
        if connection.vendor == "mysql":
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE doc SET DocTitleTokens=%s, DocTokens=%s WHERE id=%s",
                    [tokens_of(title), tokens_of("冷备"), doc.id],
                )
        try:
            resp = client.post("/docs/archive/apply/", {
                "mode": "date", "from": "2099-12-29", "to": "2099-12-29",
                "action": "archive",
            })
            assert resp.status_code == 302, resp.status_code
            assert Doc.objects.filter(pk=doc.id, pool=1).exists(), "归档未生效（pool 未置 1）"

            assert marker + " archived" not in get(client, "/docs/"), "归档稿仍出现在稿件库"
            assert marker + " archived" not in get(client, "/search/?q=1&keyword=archived"), \
                "归档稿仍出现在检索结果"

            client.post("/docs/archive/apply/", {"action": "set_include", "on": "1"})
            assert marker + " archived" in get(client, "/docs/"), "勾选纳入查询后仍未显示"
            assert marker + " archived" in get(client, "/search/?q=1&keyword=archived"), \
                "勾选纳入查询后检索仍不显示"

            client.post("/docs/archive/apply/", {"mode": "date", "from": "2099-12-29",
                                                 "to": "2099-12-29", "action": "restore"})
            assert Doc.objects.filter(pk=doc.id, pool=0).exists(), "还原未生效"
        finally:
            Doc.objects.filter(pk=doc.id).delete()
            SiteSetting.objects.filter(setting_key="archive_include").update(setting_value="")
        return "归档/隐藏/纳入/还原 全链路正常"

    check("存储池：归档与纳入查询生效", _archive_flow)

    original = SiteSetting.objects.filter(setting_key="archive_include").first()
    original_value = original.setting_value if original else None
    try:
        def _toggle_include():
            resp = client.post("/docs/archive/apply/", {"action": "set_include", "on": "1"})
            assert resp.status_code == 302, resp.status_code
            assert doclist.archive_include_enabled(), "开关未写入 site_settings"
            resp = client.post("/docs/archive/apply/", {"action": "set_include"})
            assert not doclist.archive_include_enabled(), "开关未按预期关闭"
            return "开关可开可关"

        check("存储池：纳入查询开关持久化", _toggle_include)
    finally:
        if original_value is None:
            SiteSetting.objects.filter(setting_key="archive_include").delete()
        else:
            SiteSetting.objects.update_or_create(
                setting_key="archive_include", defaults={"setting_value": original_value}
            )

    def _id_monotonic():
        """编号纯追加：彻底删除留下的空洞不得被新稿回填。"""
        a = Doc.objects.create(
            DocTitle=marker + " idA", DocContent="<p>a</p>",
            Reporter=ADMIN_UID, type=0, status=0, ver=1, DocData=_dt.now(),
        )
        b = Doc.objects.create(
            DocTitle=marker + " idB", DocContent="<p>b</p>",
            Reporter=ADMIN_UID, type=0, status=0, ver=1, DocData=_dt.now(),
        )
        try:
            assert b.id > a.id, "新建编号应递增：%s -> %s" % (a.id, b.id)
            doclist.hard_delete(a.id)  # 造一个中间空洞
            nxt = doclist.next_doc_id()
            assert nxt >= b.id + 1, "取号回填了空洞：next=%s，max=%s" % (nxt, b.id)

            # 尾号被彻底删除也不能复用（AUTO_INCREMENT 对 DELETE 不回退）
            doclist.hard_delete(b.id)
            tail_nxt = doclist.next_doc_id()
            assert tail_nxt > b.id, "尾号被复用：next=%s，删掉的是 %s" % (tail_nxt, b.id)

            resp = client.post("/docs/save/0/", {
                "DocTitle": marker + " idNew",
                "EditorContent": "<p>new</p>",
                "baseVer": "0", "gjdata": "", "doctype": "0",
            })
            assert resp.status_code in (302, 200), resp.status_code
            new = Doc.objects.filter(DocTitle=marker + " idNew").first()
            assert new is not None, "新建稿件未入库"
            assert new.id > b.id, "新稿复用了早期 ID：%s" % new.id
        finally:
            for item in (a, b):
                Doc.objects.filter(pk=item.id).delete()
            Doc.objects.filter(DocTitle=marker + " idNew").delete()
        return "空洞 %s 未被复用；新稿取 %s" % (a.id, b.id + 1)

    check("稿件编号：不复用空洞", _id_monotonic)

    def _soft_delete_flow():
        doc = Doc.objects.create(
            DocTitle=marker + " del", DocContent="<p>x</p>",
            Reporter=ADMIN_UID, type=0, status=0, ver=1, DocData=_dt.now(),
        )
        try:
            doclist.soft_delete(doc.id, 1)
            assert Doc.objects.filter(pk=doc.id, deleted_at__isnull=False).exists()
            html = get(client, "/docs/recycle/")
            assert marker + " del" in html, "回收站未列出软删稿件"
            # 软删后直链预览必须 404（否则正文仍可被读到）
            assert client.get("/docs/%d/preview/" % doc.id).status_code == 404, \
                "软删稿件仍可直接预览"
            doclist.restore(doc.id)
            assert Doc.objects.filter(pk=doc.id, deleted_at__isnull=True).exists()
        finally:
            Doc.objects.filter(pk=doc.id).delete()
        return "软删→进回收站→恢复"

    check("回收站：软删与恢复", _soft_delete_flow)

    def _pool_log():
        """存储池台账：归档/还原各留一笔，总览显示冷备数，列表可按池+记者直达。"""
        from core import rbac as _rbac
        from core.models import DocPoolLog, OAUser

        # 必须用**专用临时记者**：生产库里真实记者可能有一两千篇，按记者归档
        # 会把他的全部稿件都移入冷备（旧版测试正是因此在生产留下 1591 篇冷备）。
        reporter = OAUser.objects.create(username="__rg_pool_rep__", password="x")
        _rbac.set_user_group(reporter.id, "reporter")
        before = DocPoolLog.objects.order_by("-id").values_list("id", flat=True).first() or 0
        a = b = None
        try:
            a = Doc.objects.create(DocTitle=marker + " poolA", DocContent="<p>a</p>",
                                   Reporter=reporter.id, type=0, status=1, ver=1,
                                   DocData=_dt(2099, 12, 31, 9), gjdata=_dt(2099, 12, 31, 9))
            b = Doc.objects.create(DocTitle=marker + " poolB", DocContent="<p>b</p>",
                                   Reporter=reporter.id, type=0, status=1, ver=1,
                                   DocData=_dt(2099, 12, 31, 10), gjdata=_dt(2099, 12, 31, 10))
            client.post("/docs/archive/apply/", {
                "mode": "reporter", "reporters": str(reporter.id), "action": "archive"})
            assert Doc.objects.filter(id__in=[a.id, b.id], pool=1).count() == 2, "归档未生效"
            assert Doc.objects.filter(id__in=[a.id, b.id], pool_at__isnull=False).count() == 2, \
                "归档未记录入库时间（总览的『最近入库』会空）"

            log = DocPoolLog.objects.filter(id__gt=before).order_by("-id").first()
            assert log is not None, "归档后没有写台账"
            assert log.action == "archive" and log.mode == "reporter", \
                "台账动作/口径不符：%s/%s" % (log.action, log.mode)
            assert log.doc_count == 2, "台账篇数不符：%s" % log.doc_count
            assert str(reporter.id) in log.reporter_ids.split(","), "台账未记记者 id"

            html = get(client, "/docs/archive/")
            assert "记者冷备总览" in html and "操作记录" in html, "存储池页缺少总览/台账"
            assert reporter.username in html, "总览未列出记者"
            assert "复用条件" in html, "台账缺少复用条件入口"

            # 「复用条件」回到记者口径时应复原勾选，而不是再给一份重复的预览
            reused = get(client, "/docs/archive/?mode=reporter&reporters=%d" % reporter.id)
            assert "已选 1 位记者" in reused, "复用条件未复原勾选人数"

            cold = get(client, "/docs/?pool=1&reporter=%d" % reporter.id)
            assert marker + " poolA" in cold and marker + " poolB" in cold, \
                "按池+记者筛选没取到冷备稿"
            assert "当前筛选" in cold, "列表缺少筛选提示"
            hot = get(client, "/docs/?pool=0&reporter=%d" % reporter.id)
            assert marker + " poolA" not in hot, "pool=0 仍出现冷备稿"

            # 日期口径也用夹具独占的 2099-12-31，避免波及真实稿件
            client.post("/docs/archive/apply/", {
                "mode": "date", "from": "2099-12-31", "to": "2099-12-31",
                "action": "archive"})
            assert Doc.objects.filter(id__in=[a.id, b.id], pool_at__isnull=False).count() == 2, \
                "按日期归档未记录入库时间"

            client.post("/docs/archive/apply/", {
                "mode": "reporter", "reporters": str(reporter.id), "action": "restore"})
            assert Doc.objects.filter(id__in=[a.id, b.id], pool=0).count() == 2, "还原未生效"
            assert Doc.objects.filter(id__in=[a.id, b.id], pool_at__isnull=True).count() == 2, \
                "还原后未清空入库时间"
            last = DocPoolLog.objects.filter(id__gt=before).order_by("-id").first()
            assert last.action == "restore", "还原未写台账"
            return "台账 2 笔 / 总览 / 池+记者筛选 均正常"
        finally:
            ids = [item.id for item in (a, b) if item is not None]
            if ids:
                Doc.objects.filter(id__in=ids).delete()
            DocPoolLog.objects.filter(id__gt=before).delete()
            _rbac.set_user_group(reporter.id, "")
            reporter.delete()

    check("存储池：操作台账与冷备总览", _pool_log)

    def _history_precision():
        """编辑记录只随正文文本变化：格式/元数据不产记录不涨版，跳号不串稿。"""
        title = marker + " hist"
        client.post("/docs/save/0/", {
            "DocTitle": title, "EditorContent": "<p>初稿</p>",
            "baseVer": "0", "doctype": "0",
        })
        doc = Doc.objects.filter(DocTitle=title).order_by("-id").first()
        assert doc is not None, "实验稿件未入库"

        def _ver():
            return to_int(Doc.objects.filter(pk=doc.id).values_list("ver", flat=True).first(), 0)

        def _save(**overrides):
            current = Doc.objects.filter(pk=doc.id).values("DocTitle", "DocContent").first() or {}
            payload = {"DocTitle": current.get("DocTitle") or title,
                       "EditorContent": current.get("DocContent") or "<p></p>",
                       "baseVer": str(_ver()), "doctype": "0"}
            payload.update(overrides)
            return client.post("/docs/save/%d/" % doc.id, payload)

        try:
            def _revisions():
                return list(DocRevision.objects.filter(doc_id=doc.id).order_by("ver"))

            # ① 原样再保存：不涨版、不新增记录
            ver0 = _ver()
            _save()
            assert _ver() == ver0, "空保存也涨了版号"
            assert not _revisions(), "空保存也写了修订"

            # ② 正文改了但浏览器未给 RevDiff（JS 关/直接 POST）：服务端兜底
            _save(EditorContent="<p>二次稿</p>")
            revs = _revisions()
            assert len(revs) == 1 and ("D\x1f" in revs[0].diff_html or "I\x1f" in revs[0].diff_html), \
                "正文改动无 diff 时未补差异：%r" % (revs[0].diff_html if revs else "")
            ver1 = _ver()
            assert ver1 == ver0 + 1, "正文变更应涨一版：%s -> %s" % (ver0, ver1)

            # ③ 仅改标题：保存但不产记录、不涨版（记录只体现内容更改）
            _save(DocTitle=title + "-改名")
            assert _ver() == ver1, "仅改标题不应涨版"
            assert len(_revisions()) == 1, "仅改标题不应新增记录"
            assert (Doc.objects.filter(pk=doc.id).values_list("DocTitle", flat=True).first()
                    == title + "-改名"), "标题未保存"

            # ④ 纯格式调整（加粗）：内容未变，不产记录、不涨版，但格式要落库
            _save(DocTitle=title + "-改名", EditorContent="<p><strong>二次稿</strong></p>")
            assert _ver() == ver1, "纯格式调整不应涨版"
            assert len(_revisions()) == 1, "纯格式调整不应产记录"
            stored = Doc.objects.filter(pk=doc.id).values_list("DocContent", flat=True).first()
            assert "<strong>" in (stored or ""), "格式调整未落库：%r" % stored

            # ⑤ 正文+标题同时改：仍只一条正文记录（元数据记录属后续提升方向，暂不实现）
            _save(DocTitle=title + "-改名2", EditorContent="<p>三次稿</p>")
            revs = _revisions()
            assert len(revs) == 2 and "D\x1f" in revs[-1].diff_html and "标题：" not in revs[-1].diff_html, \
                "正文记录不应混入元数据说明：%r" % (revs[-1].diff_html if len(revs) > 1 else "")
            assert (Doc.objects.filter(pk=doc.id).values_list("DocTitle", flat=True).first()
                    == title + "-改名2"), "标题未保存"
            vers = [item.ver for item in revs]
            assert len(set(vers)) == len(vers) and vers == sorted(vers), "修订版号重复或乱序：%s" % vers

            # ⑥ 外部编号跳号（新建即彻底删除）不影响本文记录归属
            other = Doc.objects.create(
                DocTitle=marker + " hist-gap", DocContent="<p>g</p>",
                Reporter=ADMIN_UID, type=0, status=0, ver=1, DocData=_dt.now(),
            )
            doclist.hard_delete(other.id)
            _save(DocTitle=title + "-改名2", EditorContent="<p>四次稿</p>")
            revs = _revisions()
            assert len(revs) == 3 and all(item.doc_id == doc.id for item in revs), \
                "跳号后记录串到了其它稿件"

            html = get(client, "/docs/%d/edit/" % doc.id)
            assert "修改记录" in html, "修改记录入口未渲染"
        finally:
            Doc.objects.filter(pk=doc.id).delete()
            DocRevision.objects.filter(doc_id=doc.id).delete()
        return "格式/元数据不产记录不涨版；正文变更必留痕；跳号不串稿"

    check("编辑记录：准确性（含编号跳号）", _history_precision)
    _cleanup()
    # 台账是长期履历：测试制造的记录必须清掉，否则会污染开发库的「操作记录」
    from core.models import DocPoolLog as _PoolLog

    _PoolLog.objects.filter(id__gt=_log_start).delete()


# ---------------------------------------------------------------- 分页
def group_paging() -> None:
    """检索翻页：造 22 篇稿件（每页 20），验证第 2 页与第 1 页不重叠。

    这个检查是为了防住一类真实缺陷：`page` 被解析后又被重置为 1，
    页码永远无效、翻页点了没反应——页面仍返回 200，肉眼也不容易发现。
    """
    from django.db import connection
    from datetime import datetime as _dt

    client = client_for()
    marker = "__regress_page__"

    def _cleanup():
        ids = list(Doc.objects.filter(DocTitle__startswith=marker).values_list("id", flat=True))
        if not ids:
            return
        marks = ",".join(["%s"] * len(ids))
        with connection.cursor() as cur:
            for table in ("doc_tags", "doc_reporters", "doc_revisions", "doc_edit_locks"):
                try:
                    cur.execute("DELETE FROM %s WHERE doc_id IN (%s)" % (table, marks), ids)
                except Exception:  # noqa: BLE001
                    pass
            cur.execute("DELETE FROM doc WHERE id IN (%s)" % marks, ids)

    _cleanup()
    try:
        for i in range(22):
            Doc.objects.create(
                DocTitle="%s%02d" % (marker, i), DocContent="<p>分页夹具</p>",
                Reporter=ADMIN_UID, type=0, status=0, ver=1, DocData=_dt.now(),
            )

        def _page_ids(html: str) -> set[str]:
            return set(re.findall(r"%s(\d{2})" % marker, html))

        def _check_paging():
            # 必须把结果集限定到本次夹具：生产库有十几万篇，空关键词的第 2 页
            # 不会包含刚插入的测试稿（曾因此在生产误报「翻页为空」）。
            url = "/search/?ssxs=shi&keyword=%s" % marker
            first = _page_ids(get(client, url))
            second = _page_ids(get(client, url + "&iPageNum=2"))
            assert first, "第 1 页为空"
            assert second, "第 2 页为空（翻页未生效）"
            assert not (first & second), "两页内容重叠：页码被重置，翻页无效"
            return "第1页 %d 条 / 第2页 %d 条" % (len(first), len(second))

        check("检索：翻页生效", _check_paging)

        def _highlight():
            """命中关键字必须在标题里高亮（否则用户看不出为什么匹配）。"""
            html = get(client, "/search/?q=1&keyword=__regress_page__")
            assert "<mark>" in html, "检索结果未高亮命中关键字"
            assert "&lt;mark&gt;" not in html, "高亮片段被当成普通文本转义了"
            return "标题命中已高亮"

        check("检索：标题命中高亮", _highlight)

        def _check_out_of_range():
            # 同样限定到夹具：否则生产库的「末页」是陈年稿件，不包含 marker，
            # 断言会误判为「越界页码返回空」。
            html = get(client, "/search/?ssxs=shi&keyword=%s&iPageNum=99" % marker)
            ids = _page_ids(html)
            assert ids, "越界页码应回落到末页而不是空"
            return "越界回落到末页（%d 条）" % len(ids)

        check("检索：越界页码回落末页", _check_out_of_range)
    finally:
        _cleanup()


# ---------------------------------------------------------------- 模板工作台
def group_templates() -> None:
    """单据 × 路径 四种视图、内置模板下载、新建对话框自动弹出。"""
    client = client_for()

    def _views():
        seen = []
        for doc, path in (("rundown", "table"), ("docform", "table"),
                          ("rundown", "xlsx"), ("docform", "xlsx")):
            html = get(client, "/templates/?doc=%s&path=%s" % (doc, path))
            assert "Excel 模板" in html, "%s/%s 缺少路径切换" % (doc, path)
            assert "自制表" in html, "%s/%s 缺少路径切换" % (doc, path)
            seen.append("%s-%s" % (doc, path))
        return " ".join(seen)

    check("模板工作台：单据×路径四种视图", _views)

    def _builtin():
        for kind in ("rundown", "docform"):
            resp = client.get("/templates/?doc=%s&path=xlsx&download=builtin-%s" % (kind, kind))
            assert resp.status_code == 200, "%s 内置模板下载返回 %s" % (kind, resp.status_code)
            assert resp.content[:2] == b"PK", "%s 下载的不是 xlsx" % kind
            assert "filename*=UTF-8" in resp["Content-Disposition"], "%s 文件名未编码" % kind
        return "两种单据均可下载"

    check("模板工作台：内置模板下载", _builtin)

    def _dialog():
        html = get(client, "/templates/?doc=rundown&path=table&new=1")
        assert "data-auto-open" in html, "新建对话框未自动打开"
        assert 'id="tplEditor"' in html, "缺少编辑对话框"
        html2 = get(client, "/templates/?doc=docform&path=table&new=1")
        assert "rowdef" in html2, "审播单表单缺少行定义"
        return "串联单 / 审播单"

    check("模板工作台：新建对话框", _dialog)

    def _default_tpl():
        """P4：默认模板优先于「第一条」，且设置/取消可逆。

        旧站的回退是「取第一条」，改动模板顺序会悄悄改变打印结果；
        这里锁住显式默认的优先级与可撤销性。
        """
        from core import tpldefault
        from core.models import RundownTpl
        from core.rd_common import _template_for

        tpls = list(RundownTpl.objects.order_by("id")[:2])
        if len(tpls) < 2:
            return "模板不足 2 套（跳过）"
        first_id, second_id = tpls[0].id, tpls[1].id
        before = tpldefault.get_default_id("rundown")
        try:
            resp = client.post("/templates/?doc=rundown&path=table",
                               {"action": "set_default", "kind": "rundown", "id": str(second_id)})
            assert resp.status_code in (200, 302), "设置默认返回 %s" % resp.status_code
            assert tpldefault.get_default_id("rundown") == second_id, "默认模板未落库"
            html = get(client, "/templates/?doc=rundown&path=table")
            assert "取消默认" in html, "列表未显示「取消默认」（默认未生效）"
            assert _template_for(0)["id"] == second_id, "未指定模板时没选默认模板"

            resp = client.post("/templates/?doc=rundown&path=table",
                               {"action": "clear_default", "kind": "rundown"})
            assert resp.status_code in (200, 302), "取消默认返回 %s" % resp.status_code
            assert tpldefault.get_default_id("rundown") == 0, "取消默认未生效"
            assert _template_for(0)["id"] == first_id, "取消默认后没回退到第一条"
            return "默认 #%d → 取消回退 #%d" % (second_id, first_id)
        finally:
            if before:
                tpldefault.set_default_id("rundown", before)
            else:
                tpldefault.clear_default("rundown")

    check("模板工作台：默认模板优先级与回退", _default_tpl)

    def _copy_tpl():
        """复制模板：弹层预填但 id 置 0（保存即新建，不会覆盖原模板）。"""
        from core.models import DocformTpl
        from core.template_views import COL_KEYS
        from core.common import to_int as _to_int

        tpl = RundownTpl.objects.order_by("id").first()
        ftpl = DocformTpl.objects.order_by("id").first()
        if tpl is None and ftpl is None:
            return "无模板（跳过）"

        if tpl is not None:
            html = get(client, "/templates/?doc=rundown&path=table&copy=%d" % tpl.id)
            assert "data-auto-open" in html, "复制没有自动打开弹层"
            assert 'name="id" value="0"' in html, "复制时 id 没有置 0（保存会覆盖原模板）"
            assert "（副本）" in html, "复制没有预填「（副本）」名称"
            assert "复制串联单模板" in html, "弹层标题没标记为复制"

            selected = [key for key in COL_KEYS if key in (tpl.cols or "").split(",")]
            payload = {
                "action": "rundown_save", "id": "0", "name": "__regress_copy__",
                "scope": str(_to_int(tpl.scope, 0)), "headtext": tpl.headtext or "",
                "signline": tpl.signline or "", "paper": str(_to_int(tpl.paper, 0)),
                "titleprefix": tpl.titleprefix or "", "remark": "",
            }
            for key in selected:
                payload["col_" + key] = "1"
            before = RundownTpl.objects.count()
            resp = client.post("/templates/?doc=rundown&path=table", payload)
            assert resp.status_code in (200, 302), "复制保存返回 %s" % resp.status_code
            assert RundownTpl.objects.count() == before + 1, "复制保存没有新增模板"
            new = RundownTpl.objects.filter(name="__regress_copy__").first()
            assert new is not None, "复制的新模板未落库"
            expected = ",".join(selected) if selected else ",".join(COL_KEYS)
            assert (new.cols or "") == expected, "复制后列定义不一致：%s" % new.cols
            RundownTpl.objects.filter(pk=new.pk).delete()

        if ftpl is not None:
            html = get(client, "/templates/?doc=docform&path=table&copy=%d" % ftpl.id)
            assert "复制审播单模板" in html, "审播单复制弹层标题不对"
            assert 'name="id" value="0"' in html, "审播单复制时 id 没有置 0"

        return "串联单 / 审播单复制入口就绪"

    check("模板工作台：复制模板", _copy_tpl)


# ---------------------------------------------------------------- 权限设置

def group_rbac() -> None:
    """身份组/权限：默认矩阵、页面守门、改权限即时生效、用户直接指派。"""
    from core import permissions as perms_cat
    from core import rbac
    from core.models import OAUser

    users = list(OAUser.objects.order_by("id"))
    by_group: dict[str, object] = {}
    for user in users:
        by_group.setdefault(rbac.group_key_for(user), user)
    admin = by_group.get("admin")
    editor = by_group.get("editor")
    reporter = by_group.get("reporter")
    if not (admin and editor and reporter):
        check("权限：三种角色齐备（跳过）", lambda: "skipped")
        return

    admin_client = client_for(admin.id)
    editor_client = client_for(editor.id)
    reporter_client = client_for(reporter.id)

    def _defaults():
        a = rbac.permissions_for(admin)
        e = rbac.permissions_for(editor)
        r = rbac.permissions_for(reporter)
        want_a = set(perms_cat.ALL_PERMS)
        want_e = set(perms_cat.ALL_PERMS - perms_cat.EDITOR_ONLY)
        want_r = {"docs.view", "docs.create", "docs.edit.own", "docs.export",
                  "search.use", "scores.view"}
        # 「缺少默认权限」是代码/升级问题，必须失败；
        # 「多授」可能是生产在 /roles/ 有意放宽（如编辑也管回收站），只报告不失败。
        assert not (want_a - a), "管理员缺少权限：%s" % sorted(want_a - a)
        assert not (want_e - e), "编辑缺少默认权限（检查 RBAC 升级）：%s" % sorted(want_e - e)
        assert not (want_r - r), "记者缺少默认权限：%s" % sorted(want_r - r)
        assert e < a and r < e, "权限集应逐级收窄"
        extra_e, extra_r = e - want_e, r - want_r
        if extra_e or extra_r:
            return "默认权限齐备；自定义多授：编辑 %s / 记者 %s" % (
                sorted(extra_e) or "—", sorted(extra_r) or "—")
        return "管理 %d / 编辑 %d / 记者 %d" % (len(a), len(e), len(r))

    check("权限：默认矩阵（管理⊃编辑⊃记者）", _defaults)

    def _object_perm():
        """对象级判定：has_perm(perm, obj) 与 user.has_perm 形态（对齐 Django）。"""
        from datetime import datetime as _dt

        from core.models import Doc

        rep = next((u for u in OAUser.objects.exclude(id=ADMIN_UID)
                    if rbac.group_key_for(u) == "reporter"), None)
        if rep is None:
            return "无记者账号（跳过）"
        admin = OAUser.objects.get(pk=ADMIN_UID)
        mine = Doc.objects.create(DocTitle="__objperm_mine__", Reporter=rep.id, type=0,
                                  status=0, ver=1, DocData=_dt.now())
        other = Doc.objects.create(DocTitle="__objperm_other__", Reporter=ADMIN_UID, type=0,
                                   status=0, ver=1, DocData=_dt.now())
        try:
            assert rep.has_perm("docs.edit.own", mine), "本人稿件应可编辑"
            assert not rep.has_perm("docs.edit.own", other), "他人稿件不应可编辑"
            assert admin.has_perm("docs.edit.own", other), "管理员应可编辑任意稿件"
            assert rep.has_perms(["docs.view", "docs.create"]), "has_perms 组合判断失败"
            from core import scope as _scope
            assert rep.has_perm("docs.edit.own", mine) == _scope.can_edit(rep, mine), "与 can_edit 不一致"
            return "本人/他人/管理员 三态一致"
        finally:
            Doc.objects.filter(id__in=[mine.id, other.id]).delete()

    check("权限：对象级判定（has_perm 带 obj）", _object_perm)

    def _matrix_blocks():
        from core.roles_views import _catalog_by_group

        blocks = _catalog_by_group(set())
        titles = [b["title"] for b in blocks]
        dup = {t for t in titles if titles.count(t) > 1}
        assert not dup, "权限矩阵同组出现多个框：%s（CATALOG 末尾追加新权限后必须聚合）" % dup
        search = next(b for b in blocks if b["title"] == "检索与可见范围")
        keys = [i["key"] for i in search["items"]]
        assert keys == ["search.use", "search.scope.group", "search.scope.all"], "检索组应含 3 项：%s" % keys
        return "%d 个组，可见范围 3 项单框" % len(blocks)

    check("权限：矩阵按组聚合（检索单框）", _matrix_blocks)

    def _guards():
        page = admin_client.get("/roles/")
        assert page.status_code == 200, "管理员打开 /roles/ 返回 %s" % page.status_code
        for suffix in ("?g=admin", "?view=users", "?view=urole"):
            resp = admin_client.get("/roles/" + suffix)
            assert resp.status_code == 200, "/roles/%s 返回 %s" % (suffix, resp.status_code)
        # 页面级入口走原生 403（品牌页）；列表内操作仍是重定向提示
        for label, client in (("编辑", editor_client), ("记者", reporter_client)):
            resp = client.get("/roles/")
            assert resp.status_code == 403, "%s 打开 /roles/ 应 403，实际 %s" % (label, resp.status_code)
            assert "无权访问" in resp.content.decode("utf-8", "replace"), "403 未命中品牌页"
        resp = editor_client.get("/users/")
        assert resp.status_code == 403, "编辑打开 /users/ 应 403，实际 %s" % resp.status_code
        resp = editor_client.get("/migrate/")
        assert resp.status_code == 403, "编辑打开 /migrate/ 应 403，实际 %s" % resp.status_code
        return "管理员 200；编辑/记者 403（品牌页）"

    check("权限：管理页守门", _guards)

    original = set(rbac.load_config(force=True)["groups"]["reporter"]["perms"])
    original_override = rbac.load_config(force=True)["users"].get(str(reporter.id), "")
    try:
        def _grant():
            rbac.save_group("reporter", "记者", original | {"docs.delete"})
            rbac.bust_cache()
            assert rbac.has_perm(reporter, "docs.delete"), "加权限后未生效"
            return "记者临时获得 docs.delete"

        check("权限：改组权限即时生效", _grant)

        def _assign():
            rbac.set_user_group(reporter.id, "editor")
            rbac.bust_cache()
            assert rbac.has_perm(reporter, "docs.manage") or rbac.has_perm(reporter, "rundown.edit"), \
                "直接指派未生效"
            assert rbac.group_key_for(reporter) == "editor", rbac.group_key_for(reporter)
            return "记者 → editor"

        check("权限：用户直接指派优先", _assign)
    finally:
        rbac.save_group("reporter", "记者", original)
        rbac.set_user_group(reporter.id, original_override)
        rbac.bust_cache()

    def _restored():
        assert not rbac.has_perm(reporter, "docs.delete"), "清理后记者仍有删除权"
        expected = original_override or "reporter"
        assert rbac.group_key_for(reporter) == expected, rbac.group_key_for(reporter)
        return "已恢复默认"

    check("权限：清理后恢复默认", _restored)


# ---------------------------------------------------------------- 遗留列
def group_legacy() -> None:
    """旧库遗留列（urole/sflk）：模型不映射、体检命令可用、页面随列状态自适应。"""
    from io import StringIO

    from django.core.management import call_command

    from core import rbac
    from core.models import OAUser

    def _model_fields():
        names = {field.name for field in OAUser._meta.fields}
        assert "urole" not in names and "sflk" not in names, "模型仍在映射遗留列：%s" % names
        return "模型字段不含 urole/sflk"

    check("遗留列：模型不再映射", _model_fields)

    def _check_cmd():
        out = StringIO()
        call_command("legacy", "check", stdout=out)
        text = out.getvalue()
        assert "遗留列" in text, text[:120]
        return "体检命令可用"

    check("遗留列：体检命令", _check_cmd)

    def _page_consistent():
        html = client_for().get("/roles/").content.decode("utf-8")
        has_menu = 'href="/roles/?view=urole"' in html
        expected = rbac.legacy_urole_available()
        assert has_menu == expected, "菜单与列状态不一致（menu=%s, col=%s）" % (has_menu, expected)
        return "一致（%s）" % ("有 urole 列" if expected else "已删列")

    check("遗留列：权限设置页随列状态自适应", _page_consistent)


# ---------------------------------------------------------------- 站点设置 / 品牌
def group_site() -> None:
    """站点配置：登录背景默认值、Logo/背景上传与校验、设置页与登录页。"""
    import shutil
    import tempfile
    from pathlib import Path

    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.test import Client, override_settings

    from core import siteconfig

    def _presets():
        assert siteconfig.PRESET_BACKGROUNDS, "预设背景为空"
        assert "blue" in siteconfig.PRESET_BACKGROUNDS, "缺少天蓝预设"
        assert siteconfig.DEFAULT_PRESET == "blue", siteconfig.DEFAULT_PRESET
        css = siteconfig.login_bg_css()
        assert "gradient" in css, css
        return "%d 套预设（默认天蓝）" % len(siteconfig.PRESET_BACKGROUNDS)

    check("站点：登录背景有默认值", _presets)

    def _bootstrap():
        """独立部署自举：无任何配置文件时，首次保存应创建 config/site.yaml。

        背景：兜底路径曾指向旧站的 site.yaml.asp，独立部署机上读不到、
        首次保存还会因 read_text 直接 FileNotFoundError。
        """
        src = settings.SITE_CONFIG
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "site.yaml"
            assert not cfg.exists(), "前置：目标文件不应存在"
            with override_settings(SITE_CONFIG=cfg):
                siteconfig._CACHE.clear()
                siteconfig.set_site_values({"name": "自举站点", "score_total": "10"})
                assert cfg.exists(), "首次保存未创建配置文件"
                assert siteconfig.site_name() == "自举站点", "自举后站点名未生效"
                assert siteconfig.score_total() == 10, "自举后总分未生效"
                # 第二次保存走「文件已存在」的行级更新路径
                siteconfig.update_site_values("自举站点二", 12)
                assert siteconfig.site_name() == "自举站点二", "二次更新未生效"
                assert siteconfig.score_total() == 12, "二次更新总分未生效"
        with override_settings(SITE_CONFIG=src):
            siteconfig._CACHE.clear()
        return "创建 + 首写 + 二写"

    check("站点：无配置文件时自举创建", _bootstrap)

    def _brand_roundtrip():
        src = settings.SITE_CONFIG
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "site.yaml"
            shutil.copy(src, cfg)
            media = Path(tmp) / "media"
            media.mkdir()
            with override_settings(SITE_CONFIG=cfg, MEDIA_ROOT=str(media)):
                siteconfig._CACHE.clear()
                png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
                url, err = siteconfig.save_brand_image(
                    SimpleUploadedFile("logo.png", png), "logo"
                )
                assert not err and url.startswith("/media/site/logo-"), (url, err)
                siteconfig.set_site_values({"logo": url, "login_bg": "preset:ink"})
                assert siteconfig.site_logo() == url, siteconfig.site_logo()
                assert "linear-gradient" in siteconfig.login_bg_css()
                bad, err2 = siteconfig.save_brand_image(
                    SimpleUploadedFile("x.txt", b"hello"), "logo"
                )
                assert not bad and "PNG" in err2, err2
        siteconfig._CACHE.clear()
        return "上传 / 预设 / 拒绝非图片 均正常"

    check("站点：Logo 与登录背景配置", _brand_roundtrip)

    def _svg_logo():
        src = settings.SITE_CONFIG
        svg_ok = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                  b'<rect width="10" height="10"/></svg>')
        svg_bad = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>'
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "site.yaml"
            shutil.copy(src, cfg)
            media = Path(tmp) / "media"
            media.mkdir()
            with override_settings(SITE_CONFIG=cfg, MEDIA_ROOT=str(media)):
                siteconfig._CACHE.clear()
                url, err = siteconfig.save_brand_image(
                    SimpleUploadedFile("logo.svg", svg_ok), "logo", allow_svg=True
                )
                assert not err and url.endswith(".svg"), (url, err)

                bad_url, bad_err = siteconfig.save_brand_image(
                    SimpleUploadedFile("logo.svg", svg_bad), "logo", allow_svg=True
                )
                assert not bad_url and "不允许" in bad_err, bad_err

                bg_url, bg_err = siteconfig.save_brand_image(
                    SimpleUploadedFile("bg.svg", svg_ok), "login-bg"
                )
                assert not bg_url and "PNG" in bg_err, bg_err
        siteconfig._CACHE.clear()
        return "SVG Logo 可用；带脚本的 SVG 与背景 SVG 被拒"

    check("站点：SVG Logo 校验", _svg_logo)

    def _pages():
        admin_client = client_for()
        site_html = admin_client.get("/site/").content.decode("utf-8")
        assert "登录页背景" in site_html, "设置页缺少背景块"
        assert 'enctype="multipart/form-data"' in site_html, "设置页缺少上传表单"
        login_html = Client(HTTP_HOST="localhost").get("/login/").content.decode("utf-8")
        assert "auth-page" in login_html, "登录页未使用品牌布局"
        return "设置页 / 登录页就绪"

    check("站点：设置页与登录页", _pages)

    def _cache_bust():
        html = client_for().get("/docs/").content.decode("utf-8")
        assert "app.css?v=" in html, "app.css 未带缓存指纹"
        assert "bs_ui.js?v=" in html, "bs_ui.js 未带缓存指纹"
        return "静态资源带 ?v="

    check("站点：静态资源缓存指纹", _cache_bust)

    def _dark_preset():
        src = settings.SITE_CONFIG
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "site.yaml"
            shutil.copy(src, cfg)
            with override_settings(SITE_CONFIG=cfg):
                siteconfig._CACHE.clear()
                siteconfig.set_site_values({"login_bg": "preset:ink"})
                assert siteconfig.login_bg_dark(), "墨色预设应视为深色"
                siteconfig.set_site_values({"login_bg": "preset:sky"})
                assert not siteconfig.login_bg_dark(), "晨雾蓝预设应为浅色"
                siteconfig.set_site_values({"login_bg": ""})
                assert not siteconfig.login_bg_dark()
        siteconfig._CACHE.clear()
        return "深/浅背景判定正确"

    check("站点：登录背景深色判定", _dark_preset)


# ---------------------------------------------------------------- 主题配色
def group_theme() -> None:
    """主题：目录/令牌、站点默认与用户覆盖的优先级、页面实际生效。"""
    import shutil
    import tempfile
    from pathlib import Path

    from django.test import override_settings

    from core import siteconfig, themes
    from core.models import OAUser

    def _catalog():
        assert len(themes.KEYS) == 5, themes.KEYS
        assert "blue" in themes.KEYS and "ink" in themes.KEYS
        style = themes.token_style("ink")
        assert "%(" not in style, "令牌替换失败：%s" % style[:120]
        assert "--app-navbar-gradient" in style and "linear-gradient" in style
        assert "--app-nav-fg" in style, "主栏文字色令牌缺失"
        assert themes.token_style("不存在") == themes.token_style(themes.DEFAULT)
        return "5 套配色，令牌完整"

    check("主题：目录与令牌", _catalog)

    user = OAUser.objects.order_by("id").first()

    def _resolve():
        src = settings.SITE_CONFIG
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "site.yaml"
            shutil.copy(src, cfg)
            with override_settings(SITE_CONFIG=cfg):
                siteconfig._CACHE.clear()
                themes.set_user_choice(user.id, "")
                siteconfig.set_site_values({"theme": "warm"})
                key, is_user = themes.resolve(user)
                assert (key, is_user) == ("warm", False), (key, is_user)

                themes.set_user_choice(user.id, "paper")
                key, is_user = themes.resolve(user)
                assert (key, is_user) == ("paper", True), (key, is_user)

                key, _ = themes.resolve(user, preview="ink")
                assert key == "ink", key

                themes.set_user_choice(user.id, "非法主题")
                assert themes.user_choice(user.id) == "paper", "非法值不应被保存"

                themes.set_user_choice(user.id, "")
                assert themes.user_choice(user.id) == ""
        siteconfig._CACHE.clear()
        return "站点默认/用户覆盖/预览均正确"

    check("主题：解析优先级", _resolve)

    def _page():
        html = client_for().get("/docs/?theme=ink").content.decode("utf-8")
        assert 'data-theme="ink"' in html, "页面未标记主题"
        assert "--bs-primary-base" in html and "--app-navbar-gradient" in html
        html2 = client_for().get("/manage/").content.decode("utf-8")
        assert "data-theme=" in html2
        return "页面带 data-theme 与令牌"

    check("主题：页面实际生效", _page)


# ---------------------------------------------------------------- 其它
def group_misc() -> None:
    client = client_for()

    def _keepalive():
        resp = client.get("/keepalive/")
        assert resp.status_code == 200, resp.status_code
        assert resp.json() == {"ok": True}, resp.content[:80]
        assert "no-store" in resp["Cache-Control"], resp["Cache-Control"]
        if not settings.LEGACY_ASP_ROUTES:
            return "登录 True（OA_LEGACY_ASP=0，跳过 .asp 匿名探针）"
        anon = Client(HTTP_HOST="localhost").get("/keepalive.asp")
        assert anon.json() == {"ok": False}, anon.content[:80]
        return "登录 True / 匿名 False"

    check("keepalive 语义", _keepalive)

    def _legacy_routes():
        """旧站 .asp 入口的过渡兼容（受 OA_LEGACY_ASP 开关控制，默认开）。"""
        if not settings.LEGACY_ASP_ROUTES:
            return "OA_LEGACY_ASP=0（Full v2，兼容路由已撤）"
        resp = client.get("/register.asp", follow=False)
        assert resp.status_code == 302, "register.asp 返回 %s" % resp.status_code
        assert resp["Location"].startswith("/register/"), resp["Location"]
        keep = client.get("/keepalive.asp")
        assert keep.status_code == 200, "keepalive.asp 返回 %s" % keep.status_code
        assert keep.json() == {"ok": True}, keep.content[:80]
        return "register.asp 302 → /register/；keepalive.asp 200"

    check("旧站 .asp 兼容路由", _legacy_routes)

    def _global_404():
        """全局 404：关闭 DEBUG 时必须走品牌页（旧站 notfound.asp 的等价物）。"""
        from django.test import override_settings

        with override_settings(DEBUG=False):
            resp = client.get("/__no_such_page__/")
        assert resp.status_code == 404, "未知地址返回 %s" % resp.status_code
        html = resp.content.decode("utf-8", "replace")
        assert "没有找到这个页面" in html, "未使用品牌化 404 页"
        assert "Traceback" not in html, "404 页泄露了异常堆栈"
        return "品牌页 404"

    check("全局 404 品牌页", _global_404)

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

    def _wiring_selectors():
        """JS 里的静态选择器必须能在模板 / JS 注入里落地（防止 .plat-opt、.rep-row 这类断线）。"""
        import contextlib

        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import audit_wiring

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            broken = audit_wiring.audit_js_dom()
        assert broken == 0, "JS 选择器断线 %d 处：%s" % (
            broken, buffer.getvalue().strip().split("\n")[-1])
        return "0 处断线"

    check("接线：JS 选择器全部可达", _wiring_selectors)

    def _legacy_gate():
        """IE / 旧 EdgeHTML：就地渲染承接页（200，不跳转），并有 force 出口。"""
        ie_ua = "Mozilla/5.0 (Windows NT 6.1; WOW64; Trident/7.0; rv:11.0) like Gecko"
        ie = Client(HTTP_HOST="localhost", HTTP_USER_AGENT=ie_ua)
        resp = ie.get("/docs/")
        html = resp.content.decode("utf-8", "replace")
        assert resp.status_code == 200, "承接页返回 %s" % resp.status_code
        assert "浏览器版本过旧" in html, "IE 未被承接"
        assert "force=1" in html, "缺少「仍要访问」出口"
        forced = ie.get("/docs/?force=1").content.decode("utf-8", "replace")
        assert "浏览器版本过旧" not in forced, "force=1 未放行"
        modern = Client(HTTP_HOST="localhost").get("/docs/").content.decode("utf-8", "replace")
        assert "浏览器版本过旧" not in modern, "现代浏览器被误拦"
        return "IE 拦截 / force 放行 / 现代放行"

    check("旧浏览器：IE 承接页与放行", _legacy_gate)

    def _sysinfo_card():
        """管理概览只读展示版本与环境（原「资源升级页」的裁剪形态）。"""
        html = get(client, "/manage/")
        assert "版本与运行环境" in html, "缺少版本卡片"
        assert "v%s" % settings.APP_VERSION in html, "缺少应用版本号"
        assert "静态资源" in html and "表数量" in html, "缺少环境明细"
        return "v%s" % settings.APP_VERSION

    check("管理概览：版本与环境", _sysinfo_card)

    def _cli_wizards():
        """安装与迁移引导已改为 manage.py 子命令（前端不再有这两个页面）。"""
        import os as _os

        base = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
                             "core", "management", "commands")
        for name in ("install.py", "migrate_guide.py"):
            assert _os.path.exists(_os.path.join(base, name)), "缺少命令 %s" % name
        html = get(client, "/migrate/")
        assert "安装" not in html.split("<main")[0], "前端不应再出现安装入口"
        return "install / migrate_guide"

    check("引导类功能已在 CLI", _cli_wizards)

    def _tpl_page():
        tpl = DocformTpl.objects.order_by("id").first()
        if not tpl:
            return "无模板（跳过）"
        html = get(client, "/templates/")
        assert "app-page-title" in html and "模板" in html, "模板列表缺内容"
        return "ok"

    check("模板列表", _tpl_page)


def group_scope() -> None:
    """检索可见范围：身份组权限 own / group / all 的端到端效果。

    这一组覆盖的是「权限 → 查询过滤 → 预览放行」整条链，
    而不是只测权限函数本身——只测函数的话，忘了在视图里 filter 就会漏。
    """
    from datetime import datetime as _dt

    from core import rbac
    from core import scope as doc_scope
    from core.models import Doc, OAUser

    # urole 是遗留列，不是 Django 字段；按身份组挑选（与权限判定同源）
    reporter = next(
        (u for u in OAUser.objects.exclude(id=ADMIN_UID).order_by("id")
         if rbac.group_key_for(u) == "reporter"),
        None,
    )
    if reporter is None:
        check("检索范围：需要一名记者账号", False, "库内无 urole=记者 的用户")
        return

    other_doc = Doc.objects.create(
        DocTitle="__regress_scope_other__", DocContent="<p>其他记者的稿件</p>",
        Reporter=ADMIN_UID, type=0, status=0, ver=1, DocData=_dt.now(),
    )
    own_doc = Doc.objects.create(
        DocTitle="__regress_scope_own__", DocContent="<p>本人稿件</p>",
        Reporter=reporter.id, type=0, status=0, ver=1, DocData=_dt.now(),
    )
    group_key = rbac.group_key_for(reporter)
    spec = rbac.group_of(reporter)
    original = set(spec["perms"])
    # 前置：把该组重置为出厂默认，避免上次中断残留的 scope 授权让后面的用例连锁失败
    from core import permissions as perms_cat

    if group_key in perms_cat.DEFAULT_GROUPS:
        rbac.save_group(group_key, spec["label"], set(perms_cat.DEFAULT_GROUPS[group_key]["perms"]))
        rbac.bust_cache()
    client = client_for(reporter.id)

    def _own_only():
        # 关键字会在页面回显，必须看结果行里的预览链接才能判断「是否检索到」
        # 结果行用 data-pv 带 id，预览链接由 JS 拼装——断言要看 data-pv
        other_link = 'data-pv="%d"' % other_doc.id
        own_link = 'data-pv="%d"' % own_doc.id
        html = get(client, "/search/?q=1&keyword=__regress_scope_other__")
        assert other_link not in html, "仅本人范围却检索到他人稿件"
        own = get(client, "/search/?q=1&keyword=__regress_scope_own__")
        assert own_link in own, "本人稿件未出现在结果里"
        preview = client.get("/docs/%d/preview/" % other_doc.id)
        assert preview.status_code == 404, "预览他人稿件应 404"
        return "他人不可见 / 本人可见 / 预览 404"

    def _note():
        html = get(client, "/search/")
        assert "当前可见范围" in html, "页面缺少范围提示"
        return "提示条已渲染"

    def _all_scope():
        rbac.save_group(group_key, spec["label"], original | {"search.scope.all"})
        rbac.bust_cache()
        assert doc_scope.scope_of(reporter) == doc_scope.SCOPE_ALL, "权限未生效"
        html = get(client, "/search/?q=1&keyword=__regress_scope_other__")
        assert ('data-pv="%d"' % other_doc.id) in html, "授予 all 后仍检索不到他人稿件"
        preview = client.get("/docs/%d/preview/" % other_doc.id)
        assert preview.status_code == 200, "授予 all 后预览应放行"
        return "全部可见 / 预览 200"

    def _group_scope():
        rbac.save_group(group_key, spec["label"], original | {"search.scope.group"})
        rbac.bust_cache()
        assert doc_scope.scope_of(reporter) == doc_scope.SCOPE_GROUP, "本组权限未生效"
        html = get(client, "/search/?q=1&keyword=__regress_scope_other__")
        assert ('data-pv="%d"' % other_doc.id) not in html, "本组范围却看到外组（管理员）稿件"
        return "跨组不可见"

    try:
        check("检索范围：仅本人（默认）", _own_only)
        check("检索范围：页面提示当前范围", _note)
        def _list_scope():
            """稿件库列表与检索同一口径：默认只看本人，授予 all 后可见全部。"""
            client = client_for(reporter.id)
            ours = "/docs/%d/edit/" % other_doc.id
            html = get(client, "/docs/")
            assert ours not in html, "默认范围却看到他人稿件"
            assert "当前可见范围" in html, "列表缺少范围提示"
            rbac.save_group(group_key, spec["label"], original | {"search.scope.all"})
            rbac.bust_cache()
            html2 = get(client, "/docs/")
            # 可见但不可编辑：应出现「阅读」按钮（data-pv），且没有编辑链接
            assert ('data-pv="%d"' % other_doc.id) in html2, "授予 all 后未出现阅读入口"
            assert ours not in html2, "无编辑权却仍渲染编辑链接"
            # 预览本身必须放行（越权时才 404）
            assert client.get("/docs/%d/preview/" % other_doc.id).status_code == 200, "只读预览被拒"
            return "own 隐藏 / all 只读可见"

        check("可见范围：稿件库列表同口径", _list_scope)

        def _archive_pool():
            """存储池：冷备稿（pool=1）默认不可见；archive_include 开关把冷备区
            纳入「自己的可见范围」——但绝不绕过 scope（他人稿仍不可见）。"""
            from core.models import SiteSetting

            # 前置：开关与**夹具**池标记重置（上次中断可能残留）。
            # 绝不能 Doc.objects.all().update(pool=0)：生产 PG 会全表更新并触发
            # 生成列触发器，既慢又会把真实冷备稿全部拉回热区。
            SiteSetting.objects.filter(setting_key="archive_include").delete()
            Doc.objects.filter(DocTitle="__pool_own__").delete()
            Doc.objects.filter(pk=other_doc.pk).update(pool=0)
            rbac.save_group(group_key, spec["label"], original)
            rbac.bust_cache()
            client = client_for(reporter.id)
            # 自己的稿进冷备池 + 他人稿也进冷备池（验证开关不绕过 scope）
            own_archived = Doc.objects.create(
                DocTitle="__pool_own__", DocContent="<p>x</p>", Reporter=reporter.id,
                type=0, status=1, ver=1, DocData=_dt.now(), pool=1)
            other_doc.pool = 1
            other_doc.save(update_fields=["pool"])
            try:
                html = get(client, "/docs/")
                assert "__pool_own__" not in html, "自己的冷备稿仍出现在列表"
                assert ('data-pv="%d"' % other_doc.id) not in html, "他人冷备稿出现在列表"
                assert "当前可见范围" in html, "列表缺少范围提示"
                SiteSetting.objects.update_or_create(
                    setting_key="archive_include", defaults={"setting_value": "1"})
                html2 = get(client, "/docs/")
                assert "__pool_own__" in html2, "开关开启后自己的冷备稿不可见"
                assert ('data-pv="%d"' % other_doc.id) not in html2, "开关绕过了 scope"
                SiteSetting.objects.update_or_create(
                    setting_key="archive_include", defaults={"setting_value": "0"})
                html3 = get(client, "/docs/")
                assert "__pool_own__" not in html3, "开关关闭后冷备稿仍可见"
                return "冷备隐藏 / 开关纳入（不绕过 scope）/ 关闭恢复"
            finally:
                own_archived.delete()
                other_doc.pool = 0
                other_doc.save(update_fields=["pool"])

        check("可见范围：存储池归档与开关", _archive_pool)
        check("检索范围：授予「全部」后生效", _all_scope)
        check("检索范围：本组不含外组", _group_scope)
    finally:
        rbac.save_group(group_key, spec["label"], original)
        rbac.bust_cache()
        Doc.objects.filter(id__in=[other_doc.id, own_doc.id]).delete()


def group_account() -> None:
    """找回密码流程：答错限次、改密校验、改密成功。

    动机：改密分支曾因局部变量遮蔽导入函数（password_error = password_error(...)）
    而必然 UnboundLocalError——流程级回归此前没有覆盖 /findpass/，属于盲区。
    """
    from core.account_views import answer_hash
    from core.auth import verify_password
    from core.models import OAUser

    user = OAUser.objects.filter(username="__regress_fp__").first()
    if user is None:
        user = OAUser.objects.create(
            username="__regress_fp__", password="!",
            sec_q="回归密保问题?", sec_a=answer_hash("回归答案"),
        )

    def _flow():
        client = client_for()  # 未登录也可走找回密码
        client.post("/findpass/", {"step": "1", "name": "__regress_fp__"})
        # 答错：进入限次计数
        resp = client.post("/findpass/", {"step": "2", "ans": "错误答案", "np1": "", "np2": ""})
        assert "还可尝试" in resp.content.decode("utf-8", "replace"), "答错未进入限次提示"
        # 答对但新口令不合法：应提示校验错误，而不是 500（回归点）
        resp = client.post("/findpass/", {"step": "2", "ans": "回归答案", "np1": "123", "np2": "123"})
        html = resp.content.decode("utf-8", "replace")
        assert resp.status_code == 200, "改密校验分支返回 %d" % resp.status_code
        assert "新密码必须" in html, "口令校验错误未提示（原遮蔽 bug 表现为 500）"
        # 答对且口令合法：重置成功
        resp = client.post("/findpass/", {"step": "2", "ans": "回归答案", "np1": "regress-密码1", "np2": "regress-密码1"})
        html = resp.content.decode("utf-8", "replace")
        assert "密码已重置" in html, "改密成功提示缺失"
        user.refresh_from_db()
        assert verify_password("regress-密码1", user.password), "新口令未落库"
        return "限次 / 校验 / 重置 三步全通"

    try:
        check("账号：找回密码流程", _flow)
    finally:
        OAUser.objects.filter(username="__regress_fp__").delete()


def group_frontend() -> None:
    """前端 BS6 合规门禁（tools/fe_audit.py）：BS5/BS4/Bulma 残留 = 0。"""
    import subprocess
    import sys as _sys
    result = subprocess.run([_sys.executable, 'tools/fe_audit.py'],
                            capture_output=True, text=True)
    tail = [l for l in result.stdout.splitlines() if l.startswith('[')]
    assert result.returncode == 0, '前端合规红线: ' + ' | '.join(
        l for l in tail if l.startswith('[红线]')) or 'fe_audit 失败'
    check('前端：BS6 合规门禁', lambda: ' / '.join(l.replace('[通过] ', '') for l in tail if l.startswith('[通过]')))


def group_dbconf() -> None:
    """数据库配置链：env 别名（MYSQL_PASSWORD）与来源标注。"""
    from oa.settings import _engine_db_conf

    saved = {k: os.environ.pop(k) for k in list(os.environ)
             if k.startswith('MYSQL_') or k == 'OA_DB_CONFIG'}
    saved_debug = os.environ.get('OA_DEBUG')
    os.environ['OA_DEBUG'] = '1'   # 本组只测配置链，不触发生产 fail-fast 校验

    def _alias():
        os.environ['MYSQL_PASSWORD'] = 'alias-pass'
        os.environ['MYSQL_HOST'] = 'conf-test-host'
        conf = _engine_db_conf()
        assert conf['password'] == 'alias-pass', 'PASSWORD 别名未生效'
        assert conf['host'] == 'conf-test-host', 'env 应优先于 toml/默认'
        assert conf['_sources']['password'] == 'env'
        assert conf['_sources']['host'] == 'env'
        return 'PASSWORD 别名 + env 优先'

    def _pass_fallback():
        os.environ.pop('MYSQL_PASSWORD', None)
        os.environ['MYSQL_PASS'] = 'legacy-pass'
        conf = _engine_db_conf()
        assert conf['password'] == 'legacy-pass', '旧写法 MYSQL_PASS 未生效'
        os.environ['MYSQL_PASSWORD'] = 'new-pass'
        conf = _engine_db_conf()
        assert conf['password'] == 'new-pass', 'PASSWORD 应优先于 PASS'
        return 'PASS 回退 / PASSWORD 优先'

    def _dotenv():
        """manage.py 的 .env 加载：支持 export/引号/注释，且不覆盖已有变量。"""
        import sys as _sys
        import tempfile
        from pathlib import Path

        _sys.path.insert(0, os.getcwd())
        import manage

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '.env'
            path.write_text('\n'.join([
                '# comment',
                'export OA_T_A=yes',
                "OA_T_B='quoted'",
                'OA_T_KEEP=from-file',
                '',
            ]), encoding='utf-8')
            os.environ['OA_T_KEEP'] = 'from-shell'
            manage._load_dotenv(str(path))
            assert os.environ.get('OA_T_A') == 'yes', 'export 前缀未解析'
            assert os.environ.get('OA_T_B') == 'quoted', '引号未剥离'
            assert os.environ.get('OA_T_KEEP') == 'from-shell', '不得覆盖已有变量'
            for k in ('OA_T_A', 'OA_T_B', 'OA_T_KEEP'):
                os.environ.pop(k, None)
        return 'export/引号/注释/不覆盖'

    def _indexes():
        """关键查询路径的索引必须齐备（全表扫描 2 万行时单查约 200ms）。"""
        import subprocess
        import sys as _sys

        result = subprocess.run([_sys.executable, 'manage.py', 'dbindex', '--check'],
                                capture_output=True, text=True)
        assert result.returncode == 0, '索引体检失败：%s' % ((result.stdout or result.stderr).strip()[-300:])
        return '4 个索引齐备'

    try:
        # 索引检查要读真实库，必须排在会临时改 env 的用例之前
        check('数据库配置：关键索引齐备', _indexes)
        check('数据库配置：MYSQL_PASSWORD 别名', _alias)
        check('数据库配置：manage.py 加载 .env', _dotenv)
        check('数据库配置：MYSQL_PASS 回退与优先级', _pass_fallback)
    finally:
        for k in list(os.environ):
            if k.startswith('MYSQL_'):
                del os.environ[k]
        os.environ.update(saved)
        if saved_debug is None:
            os.environ.pop('OA_DEBUG', None)
        else:
            os.environ['OA_DEBUG'] = saved_debug


def group_search() -> None:
    """中文检索：FULLTEXT(bigram) 预筛 + LIKE 精筛，以及范围（标题/正文）语义。

    背景：MariaDB 无 ngram 解析器，正文 LIKE 在长正文下约 900ms（5000 条
    3500 字样例）；bigram 词元 + 复合 FULLTEXT 后降到 15ms 量级。
    """
    from datetime import datetime as _dt

    from django.db import connection

    from core.models import Doc
    from core.search_index import tokens_of

    # 关键词必须是**只可能命中夹具**的纯中文生僻串：生产库有大量真实「防汛」稿件，
    # 正文命中的 b 会被挤出第一页，旧测试因此在生产误报「正文命中缺失」。
    kw = "龘靐齉爩"
    # 检索用例统一叠加夹具独占日期：PG 的 pg_trgm 对 2 字符英文无法用索引，
    # 没有日期收窄时 `%dd%` 会全表扫描并可能跑满超时。
    day = "2099-12-31"
    day_q = "&from=%s&to=%s" % (day, day)
    a = b = None

    def _cases():
        nonlocal a, b
        # 夹具创建也放进 check，这样 REGRESS_TIMEOUT 能覆盖“创建稿件时卡住”；
        # 否则超时只保护后面的 HTTP 用例，前面取号/插入阻塞仍会整批挂死。
        progress("检索：创建夹具 a/b ...")
        a = Doc.objects.create(
            DocTitle="__regress_srch_A__ | " + kw, DocContent="<p>普通正文</p>",
            Reporter=ADMIN_UID, type=0, status=0, ver=1,
            DocData=_dt(2099, 12, 31, 9))
        b = Doc.objects.create(
            DocTitle="__regress_srch_B__ | 普通标题",
            DocContent="<p>今天开展%s应急演练</p>" % kw,
            Reporter=ADMIN_UID, type=0, status=0, ver=1,
            DocData=_dt(2099, 12, 31, 10))
        # PG 没有 bigram 词元列（检索走 DocPlain + pg_trgm），且裸 SQL 的
        # DocTitleTokens 未加双引号会被折叠成小写；只在 MariaDB 回填。
        if connection.vendor == "mysql":
            with connection.cursor() as cur:
                for doc in (a, b):
                    cur.execute("UPDATE doc SET DocTitleTokens=%s, DocTokens=%s WHERE id=%s",
                                [tokens_of(doc.DocTitle), tokens_of(doc.DocContent), doc.id])

        client = client_for()
        both = get(client, "/search/?q=1&keyword=%s%s" % (kw, day_q))
        assert ('data-pv="%d"' % a.id) in both, '标题命中缺失'
        assert ('data-pv="%d"' % b.id) in both, '正文命中缺失'
        title_only = get(client, "/search/?q=1&keyword=%s&scope=title%s" % (kw, day_q))
        assert ('data-pv="%d"' % a.id) in title_only, '仅标题范围漏标题命中'
        assert ('data-pv="%d"' % b.id) not in title_only, '仅标题范围误含正文命中'
        legacy = get(client, "/search/?ssxs=shi&keyword=%s%s" % (kw, day_q))
        assert ('data-pv="%d"' % a.id) in legacy, "旧参数 ssxs 兼容性被破坏"
        body_only = get(client, "/search/?q=1&keyword=%s&scope=content%s" % (kw, day_q))
        assert ('data-pv="%d"' % b.id) in body_only, '仅正文范围漏正文命中'
        assert ('data-pv="%d"' % a.id) not in body_only, '仅正文范围误含标题命中'
        return '标题 / 正文 / 范围隔离 3 例'

    def _coverage():
        if connection.vendor != "mysql":
            return "PG 使用 DocPlain + pg_trgm，跳过 searchsync"
        import subprocess
        import sys as _sys
        result = subprocess.run([_sys.executable, 'manage.py', 'searchsync', '--check'],
                                capture_output=True, text=True)
        assert result.returncode == 0, '检索索引未就绪：%s' % (result.stdout or result.stderr)[-200:]
        return '结构就绪且全覆盖'

    def _short_ascii():
        """英文短词（<3）曾因查询端补 `_` 而永不命中，必须退化 LIKE 后能搜到。"""
        short_day = "2099-12-30"
        doc = Doc.objects.create(
            DocTitle="__regress_srch_C__ ddd", DocContent="<p>英文短词</p>",
            Reporter=ADMIN_UID, type=0, status=0, ver=1,
            DocData=_dt(2099, 12, 30, 9))
        try:
            if connection.vendor == "mysql":
                with connection.cursor() as cur:
                    cur.execute("UPDATE doc SET DocTitleTokens=%s, DocTokens=%s WHERE id=%s",
                                [tokens_of(doc.DocTitle), tokens_of(doc.DocContent), doc.id])
            # 2 字符 LIKE 在 pg_trgm 上无法用 GIN；叠加夹具独占日期，避免全表扫描。
            html = get(client_for(), "/search/?q=1&keyword=dd&from=%s&to=%s"
                       % (short_day, short_day))
            assert ('data-pv="%d"' % doc.id) in html, "英文短词检索不到（应退化 LIKE）"
            return "dd → ddd 命中"
        finally:
            # 超时打断查询时连接可能已不可用；清理失败不能掩盖原始超时。
            try:
                doc.delete()
            except Exception:  # noqa: BLE001
                pass

    def _degrade():
        """DDL 未执行（索引不可用）时必须降级为纯 LIKE，不能 500。"""
        from core import search_index

        original = search_index.available
        try:
            search_index.available = lambda: False
            # 不要用「防汛」：生产真实稿极多，强制 LIKE 会扫全表；这里只验证
            # 降级路径不 500，用夹具独占的生僻词 + 日期即可。
            resp = client_for().get("/search/?q=1&keyword=%s%s" % (kw, day_q))
            assert resp.status_code == 200, "索引不可用时返回 %d（应降级 LIKE）" % resp.status_code
            assert ('data-pv="%d"' % a.id) in resp.content.decode("utf-8", "replace"), \
                "降级 LIKE 后夹具未命中"
        finally:
            search_index.available = original
            search_index.reset_cache()
        return "降级 LIKE，状态 200"

    try:
        check('检索：中文命中与范围隔离', _cases)
        check('检索：英文短词退化 LIKE', _short_ascii)
        check('检索：索引不可用时降级', _degrade)
        check('检索：索引结构与覆盖度', _coverage)
    finally:
        ids = [doc.id for doc in (a, b) if doc is not None]
        if ids:
            Doc.objects.filter(id__in=ids).delete()


def group_auth() -> None:
    """登录安全：历史 MD5 惰性升级为 bcrypt；连续失败限速。"""
    import hashlib

    from core.auth import hash_password
    from core.models import OAUser

    def _rehash():
        legacy = OAUser.objects.create(
            username="__regress_md5__",
            password=hashlib.md5(b"legacy-pass-1").hexdigest().upper(),
        )
        try:
            # 必须用未登录的 Client：client_for() 自带会话，登录视图会直接跳转
            resp = Client(HTTP_HOST="localhost").post(
                "/login/", {"username": "__regress_md5__", "password": "legacy-pass-1"})
            assert resp.status_code == 302, "MD5 账号登录失败"
            legacy.refresh_from_db()
            assert legacy.password.startswith("$2"), "登录后未升级为 bcrypt"
            again = Client(HTTP_HOST="localhost").post(
                "/login/", {"username": "__regress_md5__", "password": "legacy-pass-1"})
            assert again.status_code == 302, "升级后无法登录"
            return "MD5 → bcrypt，升级后仍可登录"
        finally:
            legacy.delete()

    def _throttle():
        user = OAUser.objects.create(username="__regress_thr__",
                                     password=hash_password("right-pass-1"))
        try:
            c = Client(HTTP_HOST="localhost")
            for _ in range(5):
                c.post("/login/", {"username": "__regress_thr__", "password": "wrong-pass"})
            resp = c.post("/login/", {"username": "__regress_thr__", "password": "right-pass-1"})
            html = resp.content.decode("utf-8", "replace")
            assert resp.status_code == 200, "锁定期间仍登录成功"
            assert "尝试次数过多" in html, "未提示锁定"
            return "5 次失败后锁定"
        finally:
            user.delete()

    check("登录：MD5 惰性升级", _rehash)
    check("登录：连续失败限速", _throttle)


def group_logs() -> None:
    """日志：业务命名空间与 stderr 出口（生产即 journal）。"""
    import logging

    from django.conf import settings

    def _config():
        cfg = settings.LOGGING
        assert "oa" in cfg["loggers"], "缺少 oa 业务日志命名空间"
        handler = cfg["loggers"]["oa"]["handlers"][0]
        cls = cfg["handlers"][handler]["class"]
        assert cls.endswith("StreamHandler"), "日志应走 StreamHandler（stderr→journal）"
        assert "django.request" in cfg["loggers"], "Django 请求日志未接入"
        logger = logging.getLogger("oa.docs")
        assert logger.isEnabledFor(logging.INFO), "oa 日志级别未生效"
        return "stderr 出口 + oa/django.request 命名空间"

    check("日志：配置与出口", _config)


def group_dbport() -> None:
    """数据库可移植性工具：纯函数与只读盘点（不写库）。"""
    from datetime import date, datetime
    from decimal import Decimal

    from core import dbport

    def _generated():
        expr = ("regexp_replace(regexp_replace(coalesce(`DocContent`,''),"
                "'<[^>]+>',' '),'[[:space:]　]+','')")
        out = dbport.pg_generated_expr(expr)
        assert out.count(", 'g'") == 2, "嵌套 regexp_replace 未各自补 'g'：%s" % out
        assert '\"DocContent\"' in out, "标识符未改为双引号：%s" % out
        expected = ("regexp_replace(regexp_replace(coalesce(\"DocContent\",''),"
                    " '<[^>]+>', ' ', 'g'), '" + dbport.PG_SPACE_CLASS + "+', '', 'g')")
        assert out == expected, out
        assert "\\u00A0" in out and "\\u200B" in out, "未补 NBSP/零宽空白：%s" % out
        cols = [
            dbport.Column("id", 1, "int", "int(11)", False, None,
                          extra="auto_increment"),
            dbport.Column("DocPlain", 2, "longtext", "longtext", True, None,
                          genexpr="regexp_replace(`DocTitle`,'[[:space:]]+','')"),
        ]
        table = dbport.TableMeta(name="doc", columns=cols, pk=["id"])
        copied = dbport.create_table_sql(table, "public", copy_generated=True)
        assert "GENERATED ALWAYS AS" not in copied and '"DocPlain" text' in copied, copied
        return "2 处 'g' + 双引号 + Unicode 空白类 + 生成列可原样复制"

    def _encoding():
        values = [None, "天气", 7, bytes(b"\x01"), Decimal("9.5"),
                  datetime(2026, 11, 5, 8, 0, 0, 6000), date(2026, 11, 5)]
        cols = [dbport.Column("x", 1, t, t, True, None) for t in
                ("text", "text", "int", "bit", "decimal", "datetime", "date")]
        for value, col in zip(values, cols):
            enc = dbport.encode(value)
            back = dbport.decode(enc, col)
            if isinstance(value, datetime):
                assert back == value, "datetime 往返不一致：%r → %r" % (value, back)
            elif isinstance(value, date):
                assert back == value, "date 往返不一致"
            elif isinstance(value, Decimal):
                assert back == value, "Decimal 往返不一致"
            elif isinstance(value, bytes):
                assert back is True, "bit(1) 应归一为 bool"
            else:
                assert back == value, "%r 往返不一致：%r" % (value, back)
        return "7 类取值往返一致"

    def _types():
        cases = {
            ("int", "int(11)"): "integer",
            ("bigint", "bigint(20)"): "bigint",
            ("longtext", "longtext"): "text",
            ("datetime", "datetime"): "timestamp without time zone",
            ("bit", "bit(1)"): "boolean",
            ("decimal", "decimal(4,1)"): "numeric(4,1)",
            ("varchar", "varchar(20)"): "varchar(20)",
        }
        for (dtype, ctype), want in cases.items():
            col = dbport.Column("x", 1, dtype, ctype, True, None)
            got = dbport.pg_type(col)
            assert got == want, "%s → %s（期望 %s）" % (ctype, got, want)
        return "%d 类映射正确" % len(cases)

    def _trigram():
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
        return "FULLTEXT → %s" % plans[0]["column"]

    def _audit():
        if connection.vendor != "mysql":
            return "PG 后端跳过 MariaDB dbport audit"
        report = dbport.audit()
        assert len(report["tables"]) >= 15, "盘点表数异常"
        assert report["portability"]["generated_columns"] >= 2, "生成列未计入"
        assert report["portability"]["fulltext_indexes"] >= 3, "FULLTEXT 未计入"
        fp = dbport.fingerprint()
        assert len(fp["tables"]) >= 15, "结构指纹表数异常"
        assert len(fp["digest"]) == 64, "结构指纹长度异常"
        assert fp == dbport.fingerprint(), "两次结构指纹不一致"
        return "%d 表 / 生成列 %d / FULLTEXT %d / 指纹 %d 表" % (
            len(report["tables"]), report["portability"]["generated_columns"],
            report["portability"]["fulltext_indexes"], len(fp["tables"]))

    check("数据库工具：生成列表达式改写", _generated)
    check("数据库工具：编码/解码往返", _encoding)
    check("数据库工具：类型映射", _types)
    check("数据库工具：FULLTEXT→trigram 计划", _trigram)
    check("数据库工具：只读盘点", _audit)


# ---------------------------------------------------------------- 原生结构（HANDOVER/13 阶段 1）
def group_native() -> None:
    """Django 原生结构：模型/迁移状态、冻结 DDL 覆盖、生成列与复合主键可读写。"""
    from datetime import datetime as _dt

    from django.apps import apps
    from django.core.management import call_command
    from django.db import connection, models
    from django.db.migrations.recorder import MigrationRecorder

    from core.migrations._schema_mariadb import TABLES
    from core.models import Doc, DocEditLock, DocReporter, DocTag, OAUser, Tag

    def _model_state():
        assert Doc._meta.managed is True, "Doc 仍是 managed=False"
        assert isinstance(Doc._meta.get_field("DocPlain"), models.GeneratedField)
        assert isinstance(Doc._meta.get_field("DocTitlePlain"), models.GeneratedField)
        for model in (DocTag, DocReporter, DocEditLock):
            assert isinstance(model._meta.pk, models.CompositePrimaryKey), \
                "%s 未使用复合主键" % model.__name__
        assert DocTag._meta.get_field("doc").remote_field.model is Doc
        assert DocReporter._meta.get_field("user").remote_field.model is OAUser
        assert Doc._meta.get_field("ver").db_default == 1
        assert Doc._meta.get_field("pool").db_default == 0
        return "managed=True；生成列 2；复合主键 3；真外键"

    check("原生结构：模型与迁移状态", _model_state)

    def _ddl_covers_models():
        model_tables = {m._meta.db_table for m in apps.get_app_config("core").get_models()}
        ddl_tables = {name for name, _ in TABLES}
        assert model_tables == ddl_tables, \
            "冻结 DDL 与模型表不一致：缺 %s / 多 %s" % (
                sorted(model_tables - ddl_tables), sorted(ddl_tables - model_tables))
        return "%d 张表一一对应" % len(model_tables)

    check("原生结构：冻结 DDL 覆盖全部表", _ddl_covers_models)

    def _pg_ddl_covers_models():
        from core.migrations._schema_postgres import POST_DDL, TABLES as PG_TABLES

        model_tables = {m._meta.db_table for m in apps.get_app_config("core").get_models()}
        ddl_tables = {name for name, _ in PG_TABLES}
        assert model_tables == ddl_tables, \
            "PG DDL 与模型表不一致：缺 %s / 多 %s" % (
                sorted(model_tables - ddl_tables), sorted(ddl_tables - model_tables))
        doc_ddl = dict(PG_TABLES)["doc"]
        assert '"DocPlain" text' in doc_ddl and "GENERATED ALWAYS" not in doc_ddl, \
            "PG DocPlain 应为普通列 + 触发器"
        joined = "\n".join(POST_DDL)
        assert "oa_doc_plain_trigger" in joined and "pg_trgm" in joined, \
            "PG 迁移缺少生成列触发器/trgm"
        return "%d 张表 + 触发器 + trgm" % len(PG_TABLES)

    check("原生结构：PG 冻结 DDL 覆盖全部表", _pg_ddl_covers_models)

    def _migration_applied():
        applied = MigrationRecorder(connection).applied_migrations()
        assert ("core", "0001_initial") in applied, "core.0001_initial 未登记"
        try:
            call_command("makemigrations", "core", check=True, dry_run=True, verbosity=0)
        except SystemExit as exc:
            assert exc.code == 0, "模型与迁移状态不一致（makemigrations --check 失败）"
        return "0001_initial 已应用；模型无未生成变更"

    check("原生结构：迁移已应用且状态一致", _migration_applied)

    def _native_rw():
        doc = Doc.objects.create(
            DocTitle="原 生 结 构", DocContent="<p>天 气</p>",
            Reporter=ADMIN_UID, type=0, status=0, DocData=_dt.now(),
        )
        tag = Tag.objects.create(name="__regress_native__", kind=2)
        try:
            doc.refresh_from_db()
            assert doc.ver == 1 and doc.pool == 0, "db_default 未生效：%s/%s" % (doc.ver, doc.pool)
            assert doc.DocTitlePlain == "原生结构", "标题生成列不符：%r" % doc.DocTitlePlain
            assert doc.DocPlain == "天气", "正文生成列不符：%r" % doc.DocPlain

            DocTag.objects.create(doc_id=doc.id, tag_id=tag.id)
            assert DocTag.objects.filter(doc_id=doc.id, tag_id=tag.id).exists(), \
                "复合主键关联写入/查询失败"
            DocReporter.objects.create(doc_id=doc.id, user_id=ADMIN_UID, score=9.5)
            assert DocReporter.objects.filter(doc_id=doc.id, user_id=ADMIN_UID).exists(), \
                "doc_reporters 复合主键写入失败"
        finally:
            DocTag.objects.filter(doc_id=doc.id).delete()
            DocReporter.objects.filter(doc_id=doc.id).delete()
            tag.delete()
            Doc.objects.filter(pk=doc.id).delete()
        return "生成列重算；复合主键插入/查询/清理"

    check("原生结构：生成列与复合主键可读写", _native_rw)


GROUPS = {
    "dbport": group_dbport,
    "native": group_native,
    "logs": group_logs,
    "auth": group_auth,
    "search": group_search,
    "dbconf": group_dbconf,
    "frontend": group_frontend,
    "account": group_account,
    "scope": group_scope,
    "pages": group_pages,
    "docs": group_docs,
    "collab": group_collab,
    "rundown": group_rundown,
    "rundown_write": group_rundown_write,
    "misc": group_misc,
    "common": group_common,
    "rbac": group_rbac,
    "legacy": group_legacy,
    "site": group_site,
    "theme": group_theme,
    "paging": group_paging,
    "storage": group_storage,
    "templates": group_templates,
}


def main(argv: list[str]) -> int:
    global VERBOSE
    if "-v" in argv or "--verbose" in argv:
        VERBOSE = True
    if "--list" in argv:
        print("检查组:", " ".join(GROUPS))
        return 0
    from core.models import OAUser as _OAUser

    _admin = _OAUser.objects.filter(pk=ADMIN_UID).first()
    _emit("管理员会话：%s (uid=%d)；可用 REGRESS_UID 覆盖"
          % ((_admin.username if _admin else "?"), ADMIN_UID))
    if VERBOSE:
        _emit("逐项输出已开启%s" % (
            "；单检查超时 %ss" % CHECK_TIMEOUT if CHECK_TIMEOUT else ""))
    names = [a for a in argv if not a.startswith("-")] or list(GROUPS)
    unknown = [n for n in names if n not in GROUPS]
    if unknown:
        print("未知检查组:", unknown)
        return 2

    for name in names:
        _emit("=== %s ===" % name)
        GROUPS[name]()

    failed = [r for r in RESULTS if not r[1]]
    if not VERBOSE:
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
