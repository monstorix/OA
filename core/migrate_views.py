"""迁移数据体检（v2）：结构探测/补齐、数据转换、旧库迁入、无主指定、新媒标记。

旧站对应 admin_migrate.asp。实现上刻意规避旧站缺陷：
- doc_old 迁入改为「单行事务」（稿件+绑定+台账一起提交，失败整行回滚）；
- 主记者自愈/绑定补全使用参数化 SQL 与明确计数；
- 不依赖 ADODB 静默失败语义，所有写操作异常都会回传错误。
"""

from __future__ import annotations

from datetime import datetime

from django.db import connection, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from core.decorators import require_perm, role_required
from core.doclist import next_doc_id
from core.models import Doc, DocReporter, OAUser
from core.common import parse_ids, user_exists
from core import rbac

def _q(name: str) -> str:
    """按当前后端引用标识符（PG 的大小写敏感列名必须加双引号）。

    旧库列名是 `Reporter`/`DocTitle` 这类驼峰；MySQL 不区分大小写，裸写能过，
    PostgreSQL 会把未引用的标识符折叠成小写，于是 `d.Reporter` 变成
    `d.reporter` 并报 `column d.reporter does not exist`。所有裸 SQL 的驼峰列
    一律经这里引用。
    """
    return connection.ops.quote_name(name)


STRUCT_CHECKS = [
    ("doc.DocPlain", "doc", "DocPlain"),
    ("doc.DocTitlePlain", "doc", "DocTitlePlain"),
    ("doc.ver", "doc", "ver"),
    ("doc.status", "doc", "status"),
    ("doc.type", "doc", "type"),
    ("doc.modder", "doc", "modder"),
    ("doc.modtime", "doc", "modtime"),
    ("tags.kind", "tags", "kind"),
    ("oauser.sec_q", "oauser", "sec_q"),
    ("oauser.sec_a", "oauser", "sec_a"),
]
STRUCT_TABLES = [
    "doc",
    "oauser",
    "tags",
    "doc_tags",
    "doc_reporters",
    "site_settings",
    "doc_old",
    "doc_old_map",
]

def _probe_structure():
    # PG 没有 DATABASE()；information_schema 用 current_schema() 取当前 search_path
    # 的第一个 schema（生产是 public，演练可指向独立 schema）。
    schema = "current_schema()" if connection.vendor == "postgresql" else "DATABASE()"
    with connection.cursor() as cur:
        cur.execute(
            "SELECT TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA=" + schema
        )
        columns = {(row[0], row[1]) for row in cur.fetchall()}
        cur.execute(
            "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
            "WHERE TABLE_SCHEMA=" + schema
        )
        tables = {row[0] for row in cur.fetchall()}
    checks = []
    for label, table, column in STRUCT_CHECKS:
        checks.append({"label": label, "ok": (table, column) in columns, "group": "结构"})
    for table in STRUCT_TABLES:
        checks.append({"label": f"{table} 表", "ok": table in tables, "group": "表"})
    return checks, columns, tables

def _fix_structure(columns: set, tables: set) -> list[str]:
    """补齐缺失结构；返回失败说明（空列表=全部成功/无需补建）。"""
    errors: list[str] = []
    if connection.vendor == "postgresql":
        # PG 的 DDL 由 core/migrations 管理；本页不再执行 MariaDB 方言的 ALTER
        # （mediumtext / ENGINE=InnoDB / ADD COLUMN IF NOT EXISTS 的旧写法）。
        missing = [label for label, table, column in STRUCT_CHECKS
                   if (table, column) not in columns]
        # doc_old 是旧 ASP 源表，PG 生产通常不迁；不作为硬性缺失
        missing += ["%s 表" % t for t in STRUCT_TABLES
                    if t not in tables and t != "doc_old"]
        if missing:
            return ["PostgreSQL 结构由 core/migrations 管理（0001 为冻结 DDL，"
                    "migrate 不改既有表）；缺失项请按迁移流程核对：" + "、".join(missing)]
        with connection.cursor() as cur:
            cur.execute("UPDATE doc SET status=0 WHERE status IS NULL")
            cur.execute("UPDATE doc SET type=0 WHERE type IS NULL")
        return []
    statements: list[tuple[str, str]] = []
    if "doc_reporters" not in tables:
        statements.append(
            (
                "doc_reporters 表",
                "CREATE TABLE IF NOT EXISTS doc_reporters ("
                "doc_id int NOT NULL, user_id int NOT NULL, score decimal(4,1) NULL, "
                "PRIMARY KEY (doc_id, user_id), KEY FK_dr_user (user_id), "
                "CONSTRAINT FK_dr_doc FOREIGN KEY (doc_id) REFERENCES doc (id) "
                "ON DELETE CASCADE ON UPDATE NO ACTION, "
                "CONSTRAINT FK_dr_user FOREIGN KEY (user_id) REFERENCES oauser (id) "
                "ON DELETE CASCADE ON UPDATE NO ACTION"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci",
            )
        )
    if ("doc", "DocPlain") not in columns:
        statements.append(
            (
                "doc.DocPlain",
                "ALTER TABLE doc ADD COLUMN DocPlain mediumtext GENERATED ALWAYS AS ("
                "regexp_replace(regexp_replace(coalesce(DocContent,''),'<[^>]+>',' '),"
                "'[[:space:]　]+','')) STORED",
            )
        )
    if ("doc", "DocTitlePlain") not in columns:
        statements.append(
            (
                "doc.DocTitlePlain",
                "ALTER TABLE doc ADD COLUMN DocTitlePlain mediumtext GENERATED ALWAYS AS ("
                "regexp_replace(coalesce(DocTitle,''),'[[:space:]　]+','')) STORED",
            )
        )
    if ("doc", "ver") not in columns:
        statements.append(("doc.ver", "ALTER TABLE doc ADD COLUMN ver int NOT NULL DEFAULT 1"))
    if ("doc", "status") not in columns:
        statements.append(("doc.status", "ALTER TABLE doc ADD COLUMN status bigint NULL"))
    if ("doc", "type") not in columns:
        statements.append(("doc.type", "ALTER TABLE doc ADD COLUMN type bigint NULL"))
    if ("doc", "modder") not in columns:
        statements.append(("doc.modder", "ALTER TABLE doc ADD COLUMN modder int NULL"))
    if ("doc", "modtime") not in columns:
        statements.append(("doc.modtime", "ALTER TABLE doc ADD COLUMN modtime datetime NULL"))
    if ("oauser", "sec_q") not in columns:
        statements.append(("oauser.sec_q", "ALTER TABLE oauser ADD COLUMN sec_q varchar(100) NULL"))
    if ("oauser", "sec_a") not in columns:
        statements.append(("oauser.sec_a", "ALTER TABLE oauser ADD COLUMN sec_a varchar(225) NULL"))
    if ("tags", "kind") not in columns:
        statements.append(("tags.kind", "ALTER TABLE tags ADD COLUMN kind tinyint NOT NULL DEFAULT 3"))

    for label, sql in statements:
        try:
            with connection.cursor() as cur:
                cur.execute(sql)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}：{exc}")

    if not errors:
        with connection.cursor() as cur:
            cur.execute("UPDATE doc SET status=0 WHERE status IS NULL")
            cur.execute("UPDATE doc SET type=0 WHERE type IS NULL")
    return errors

def _probe_data() -> dict:
    rep = _q("Reporter")
    total = Doc.objects.count()
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM doc d WHERE d.{r} IS NOT NULL AND d.{r} <> 0 "
            "AND EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.{r})".format(r=rep)
        )
        rep_ok = int(cur.fetchone()[0])
    result = {
        "total": total,
        "rep_ok": rep_ok,
        "rep_bad": total - rep_ok,
        "bind_rows": -1,
        "bind_orphan": -1,
        "bind_missing": -1,
        "rep_heal": -1,
    }
    _, _, tables = _probe_structure()
    if "doc_reporters" not in tables:
        return result
    with connection.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM doc_reporters")
        result["bind_rows"] = int(cur.fetchone()[0])
        cur.execute(
            "SELECT COUNT(*) FROM doc_reporters dr "
            "WHERE NOT EXISTS (SELECT 1 FROM doc d WHERE d.id=dr.doc_id) "
            "OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id=dr.user_id)"
        )
        result["bind_orphan"] = int(cur.fetchone()[0])
        cur.execute(
            "SELECT COUNT(*) FROM doc d INNER JOIN oauser u ON u.id=d.{r} "
            "WHERE d.{r} > 0 AND NOT EXISTS ("
            "SELECT 1 FROM doc_reporters dr WHERE dr.doc_id=d.id AND dr.user_id=d.{r})".format(r=rep)
        )
        result["bind_missing"] = int(cur.fetchone()[0])
        cur.execute(
            "SELECT COUNT(*) FROM doc d "
            "WHERE (d.{r} IS NULL OR d.{r}=0 "
            "OR NOT EXISTS (SELECT 1 FROM oauser u2 WHERE u2.id=d.{r})) "
            "AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id=d.id)".format(r=rep)
        )
        result["rep_heal"] = int(cur.fetchone()[0])
    return result

def _convert_data() -> dict:
    result = {"orphan": -1, "binding": -1, "heal": -1, "reattach": -1, "errors": []}
    _, _, tables = _probe_structure()
    if "doc_reporters" not in tables:
        return result
    rep = _q("Reporter")
    before = _probe_data()
    try:
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute(
                    "DELETE FROM doc_reporters "
                    "WHERE doc_id NOT IN (SELECT id FROM doc) "
                    "OR user_id NOT IN (SELECT id FROM oauser)"
                )
                cur.execute(
                    "INSERT INTO doc_reporters (doc_id, user_id) "
                    "SELECT d.id, d.{r} FROM doc d INNER JOIN oauser u ON u.id=d.{r} "
                    "WHERE d.{r} > 0 AND NOT EXISTS ("
                    "SELECT 1 FROM doc_reporters dr WHERE dr.doc_id=d.id AND dr.user_id=d.{r})"
                    .format(r=rep)
                )
                # 不用 MySQL 的 `UPDATE doc d SET d.col=…`：PG 不允许 SET 里带表别名，
                # 且 `UPDATE … JOIN` 是 MySQL 方言。这里用两库都认的相关子查询写法。
                cur.execute(
                    "UPDATE doc SET {r}=("
                    "SELECT MIN(dr.user_id) FROM doc_reporters dr WHERE dr.doc_id=doc.id) "
                    "WHERE (doc.{r} IS NULL OR doc.{r}=0 "
                    "OR NOT EXISTS (SELECT 1 FROM oauser u2 WHERE u2.id=doc.{r})) "
                    "AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id=doc.id)"
                    .format(r=rep)
                )
                if "doc_old_map" in tables:
                    if connection.vendor == "postgresql":
                        cur.execute(
                            "UPDATE doc SET {r}=m.old_reporter FROM doc_old_map m "
                            "WHERE m.doc_id=doc.id "
                            "AND (doc.{r} IS NULL OR doc.{r}=0) "
                            "AND m.old_reporter > 0 "
                            "AND EXISTS (SELECT 1 FROM oauser u WHERE u.id=m.old_reporter)"
                            .format(r=rep)
                        )
                    else:
                        cur.execute(
                            "UPDATE doc d INNER JOIN doc_old_map m ON m.doc_id=d.id "
                            "SET {r}=m.old_reporter "
                            "WHERE (d.{r} IS NULL OR d.{r}=0) "
                            "AND m.old_reporter > 0 "
                            "AND EXISTS (SELECT 1 FROM oauser u WHERE u.id=m.old_reporter)"
                            .format(r=rep)
                        )
                    cur.execute(
                        "INSERT INTO doc_reporters (doc_id, user_id) "
                        "SELECT d.id, d.{r} FROM doc d INNER JOIN doc_old_map m ON m.doc_id=d.id "
                        "WHERE d.{r} > 0 AND NOT EXISTS ("
                        "SELECT 1 FROM doc_reporters dr WHERE dr.doc_id=d.id AND dr.user_id=d.{r})"
                        .format(r=rep)
                    )
        after = _probe_data()
        result["orphan"] = max(0, before["bind_orphan"] - after["bind_orphan"])
        result["binding"] = max(0, before["bind_missing"] - after["bind_missing"])
        result["heal"] = max(0, before["rep_heal"] - after["rep_heal"])
        if "doc_old_map" in tables:
            result["reattach"] = max(0, before["rep_bad"] - after["rep_bad"])
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(str(exc))
    return result

def _old_stats() -> dict:
    _, _, tables = _probe_structure()
    stats = {
        "exists": "doc_old" in tables,
        "map_exists": "doc_old_map" in tables,
        "total": 0,
        "migrated": 0,
        "pending": 0,
        "filled": 0,
        "pending_ok": 0,
        "pending_bad": 0,
        "fix_count": 0,
        "fix_rows": [],
    }
    if "doc_old" not in tables:
        return stats
    # doc_old 是从旧 ASP 库带过来的表，列名/存在性不完全固定：按实际列引用，
    # 缺列时降级为 0，而不是让整个 /migrate/ 页面 500。
    old_cols = _old_columns()
    content = _q("DocContent") if "DocContent" in old_cols else ""
    old_rep = _q("Reporter") if "Reporter" in old_cols else ""
    doc_rep = _q("Reporter")
    title = _q("DocTitle")
    with connection.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM doc_old")
        stats["total"] = int(cur.fetchone()[0])
        if "doc_old_map" in tables:
            cur.execute("SELECT COUNT(*) FROM doc_old_map")
            stats["migrated"] = int(cur.fetchone()[0])
        stats["pending"] = max(0, stats["total"] - stats["migrated"])
        if content:
            cur.execute(
                "SELECT COUNT(*) FROM doc_old WHERE {c} IS NOT NULL AND {c} <> ''"
                .format(c=content)
            )
            stats["filled"] = int(cur.fetchone()[0])
        if stats["pending"] and old_rep:
            cur.execute(
                "SELECT COUNT(*) FROM doc_old o WHERE NOT EXISTS ("
                "SELECT 1 FROM doc_old_map m WHERE m.old_id=o.id) "
                "AND o.{r} IS NOT NULL AND o.{r} > 0 "
                "AND EXISTS (SELECT 1 FROM oauser u WHERE u.id=o.{r})"
                .format(r=old_rep)
            )
            stats["pending_ok"] = int(cur.fetchone()[0])
            stats["pending_bad"] = stats["pending"] - stats["pending_ok"]
        if "doc_old_map" in tables:
            cur.execute(
                "SELECT COUNT(*) FROM doc_old_map m INNER JOIN doc d ON d.id=m.doc_id "
                "WHERE d.{r} IS NULL OR d.{r}=0 "
                "OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.{r})"
                .format(r=doc_rep)
            )
            stats["fix_count"] = int(cur.fetchone()[0])
            if stats["fix_count"]:
                cur.execute(
                    "SELECT m.doc_id, d.{t}, m.old_reporter FROM doc_old_map m "
                    "INNER JOIN doc d ON d.id=m.doc_id "
                    "WHERE d.{r} IS NULL OR d.{r}=0 "
                    "OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.{r}) "
                    "ORDER BY m.doc_id DESC LIMIT 20"
                    .format(t=title, r=doc_rep)
                )
                stats["fix_rows"] = [
                    {"doc_id": row[0], "title": row[1] or "", "old_reporter": row[2] or 0}
                    for row in cur.fetchall()
                ]
    return stats

def _old_columns() -> set[str]:
    schema = "current_schema()" if connection.vendor == "postgresql" else "DATABASE()"
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA=" + schema + " AND TABLE_NAME='doc_old'"
        )
        return {row[0] for row in cur.fetchall()}

def _cdb(raw):
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None

@require_POST
@role_required()
def migrate_oldmig(request):
    if not rbac.has_perm(request.user, "migrate.run"):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    _, _, tables = _probe_structure()
    if "doc_old" not in tables:
        return JsonResponse({"ok": False, "msg": "doc_old 表不存在"}, status=400)
    if (request.POST.get("go") or "") != "1":
        return JsonResponse({"ok": False, "msg": "请求无效"}, status=400)
    if "doc_old_map" not in tables:
        try:
            with connection.cursor() as cur:
                if connection.vendor == "postgresql":
                    cur.execute(
                        "CREATE TABLE IF NOT EXISTS doc_old_map ("
                        "old_id integer PRIMARY KEY, doc_id integer NOT NULL UNIQUE, "
                        "old_reporter integer, "
                        "migrated_at timestamp without time zone NOT NULL)"
                    )
                else:
                    cur.execute(
                        "CREATE TABLE IF NOT EXISTS doc_old_map ("
                        "old_id int NOT NULL, doc_id int NOT NULL, old_reporter int NULL, "
                        "migrated_at datetime NOT NULL, PRIMARY KEY (old_id), "
                        "UNIQUE KEY uq_oldmap_doc (doc_id)"
                        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
                    )
        except Exception as exc:  # noqa: BLE001
            return JsonResponse({"ok": False, "msg": f"创建台账表失败：{exc}"}, status=500)

    cols = _old_columns()
    # doc_old 的列名保留旧库驼峰；按实际列引用，未被迁入的可选列不参与 select
    select_names = [name for name in ("DocTitle", "DocContent", "DocData", "Reporter")
                    if name in cols]
    optional = [name for name in ("gjdata", "modder", "modtime", "status", "type")
                if name in cols]
    if not select_names:
        return JsonResponse(
            {"ok": False, "msg": "doc_old 缺少必要列（DocTitle/DocContent/DocData/Reporter）"},
            status=400,
        )
    select_exprs = [_q(name) for name in select_names + optional]
    with connection.cursor() as cur:
        cur.execute(
            "SELECT id FROM doc_old o WHERE NOT EXISTS ("
            "SELECT 1 FROM doc_old_map m WHERE m.old_id=o.id) ORDER BY id LIMIT 200"
        )
        old_ids = [int(row[0]) for row in cur.fetchall()]

    migrated = 0
    errors: list[str] = []
    for old_id in old_ids:
        try:
            with transaction.atomic():
                with connection.cursor() as cur:
                    select_sql = ("SELECT " + ",".join(select_exprs)
                                  + " FROM doc_old WHERE id=%s")
                    cur.execute(select_sql, [old_id])
                    row = cur.fetchone()
                if row is None:
                    continue
                values = dict(zip(select_names + optional, row))
                reporter_raw = int(values.get("Reporter") or 0)
                reporter = reporter_raw if user_exists(reporter_raw) else None
                modder_raw = int(values.get("modder") or 0) if "modder" in values else 0
                modder = modder_raw if user_exists(modder_raw) else None
                status = int(values.get("status") or 0) if "status" in values else 0
                status = status if status in (0, 1, 2) else 0
                dtype = int(values.get("type") or 0) if "type" in values else 0
                dtype = dtype if dtype in (0, 1) else 0
                new_id = next_doc_id()
                with connection.cursor() as cur:
                    cur.execute(
                        "INSERT INTO doc (id, {t}, {c}, {d}, {g}, {r}, {md}, {mt}, {st}, {ty}) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)".format(
                            t=_q("DocTitle"), c=_q("DocContent"), d=_q("DocData"),
                            g=_q("gjdata"), r=_q("Reporter"), md=_q("modder"),
                            mt=_q("modtime"), st=_q("status"), ty=_q("type")),
                        [
                            new_id,
                            values.get("DocTitle") or "",
                            values.get("DocContent") or "",
                            _cdb(values.get("DocData")),
                            _cdb(values.get("gjdata")),
                            reporter,
                            modder,
                            _cdb(values.get("modtime")),
                            status,
                            dtype,
                        ],
                    )
                    if reporter:
                        DocReporter.objects.bulk_create(
                            [DocReporter(doc_id=new_id, user_id=reporter)],
                            ignore_conflicts=True,
                        )
                    cur.execute(
                        "INSERT INTO doc_old_map (old_id,doc_id,old_reporter,migrated_at) "
                        "VALUES (%s,%s,%s,NOW())",
                        [old_id, new_id, reporter_raw if reporter_raw > 0 else None],
                    )
            migrated += 1
        except Exception as exc:  # noqa: BLE001
            if len(errors) < 5:
                errors.append(f"doc_old #{old_id}：{exc}")
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM doc_old o WHERE NOT EXISTS ("
            "SELECT 1 FROM doc_old_map m WHERE m.old_id=o.id)"
        )
        remaining = int(cur.fetchone()[0])
    return JsonResponse(
        {"ok": True, "migrated": migrated, "remaining": remaining, "errors": errors},
        json_dumps_params={"ensure_ascii": False},
    )

@require_POST
@role_required()
def migrate_assign(request):
    if not rbac.has_perm(request.user, "migrate.run"):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    docs = parse_ids(request.POST.get("docs") or "")
    users = parse_ids(request.POST.get("users") or "")
    if not docs or not users:
        return JsonResponse({"ok": False, "msg": "未提供有效的稿件或记者清单"})
    if len(docs) > 500:
        return JsonResponse({"ok": False, "msg": "单批最多指定 500 篇，请分批执行"})
    valid_users = set(OAUser.objects.filter(id__in=users).values_list("id", flat=True))
    missing = [str(uid) for uid in users if uid not in valid_users]
    if missing:
        return JsonResponse({"ok": False, "msg": f"记者ID {','.join(missing)} 在用户表中不存在"})
    main_uid = users[0]
    rep = _q("Reporter")
    in_docs = ",".join(["%s"] * len(docs))
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM doc WHERE id IN (" + in_docs + ") "
                "AND ({r} IS NULL OR {r}=0)".format(r=rep),
                docs,
            )
            before_unassigned = int(cur.fetchone()[0])
            cur.execute(
                "SELECT COUNT(*) FROM doc_reporters WHERE doc_id IN (" + in_docs + ")",
                docs,
            )
            before_bind = int(cur.fetchone()[0])
            cur.execute(
                "UPDATE doc SET {r}=%s WHERE id IN ({ids}) "
                "AND ({r} IS NULL OR {r}=0)".format(r=rep, ids=in_docs),
                [main_uid, *docs],
            )
            for uid in users:
                cur.execute(
                    "INSERT INTO doc_reporters (doc_id,user_id) "
                    "SELECT d.id,%s FROM doc d WHERE d.id IN ({ids}) "
                    "AND d.{r}=%s AND NOT EXISTS ("
                    "SELECT 1 FROM doc_reporters x WHERE x.doc_id=d.id AND x.user_id=%s)"
                    .format(ids=in_docs, r=rep),
                    [uid, *docs, main_uid, uid],
                )
            cur.execute(
                "SELECT COUNT(*) FROM doc WHERE id IN (" + in_docs + ") "
                "AND ({r} IS NULL OR {r}=0)".format(r=rep),
                docs,
            )
            after_unassigned = int(cur.fetchone()[0])
            cur.execute(
                "SELECT COUNT(*) FROM doc_reporters WHERE doc_id IN (" + ",".join(["%s"] * len(docs)) + ")",
                docs,
            )
            after_bind = int(cur.fetchone()[0])
    return JsonResponse(
        {
            "ok": True,
            "assigned": before_unassigned - after_unassigned,
            "bound": after_bind - before_bind,
        }
    )

@role_required()
def migrate_page(request):
    denied = require_perm(request, "migrate.run", raise_exception=True)
    if denied:
        return denied

    action_result = ""
    convert_result = None
    fix_result = None

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "fixstruct":
            checks, columns, tables = _probe_structure()
            fix_result = _fix_structure(columns, tables)
            action_result = "结构体检与补齐已执行。" if not fix_result else "结构补齐存在失败项。"
        elif action == "convert":
            convert_result = _convert_data()
            action_result = "数据转换已执行。"
        elif action == "docmark":
            Doc.objects.update(type=0)
            Doc.objects.filter(DocTitle__contains="【新媒用稿】").update(type=1)
            action_result = "新媒用稿标记已执行（幂等，可重复运行）。"
        elif action in ("oldmig", "assign"):
            return JsonResponse({"ok": False, "msg": "请求方式不正确"}, status=400)

    checks, columns, tables = _probe_structure()
    data_stats = _probe_data()
    old_stats = _old_stats()
    unassigned = list(
        Doc.objects.filter(Q(Reporter__isnull=True) | Q(Reporter=0)).order_by("id")[:500]
    )
    unassigned_rows = [
        {
            "id": doc.id,
            "title": doc.DocTitle or "",
            "date": doc.DocData.strftime("%Y-%m-%d %H:%M") if doc.DocData else "",
        }
        for doc in unassigned
    ]
    users = [
        {"id": u.id, "username": u.username or "", "group": rbac.label_for(u)}
        for u in OAUser.objects.order_by("id")
    ]

    total_docs = Doc.objects.count()
    newmedia = Doc.objects.filter(type=1).count()
    tag_marked = Doc.objects.filter(DocTitle__contains="【新媒用稿】").count()

    return render(
        request,
        "migrate/index.html",
        {
            "checks": checks,
            "missing_count": sum(1 for item in checks if not item["ok"]),
            "data_stats": data_stats,
            "old_stats": old_stats,
            "unassigned_rows": unassigned_rows,
            "unassigned_count": len(unassigned_rows),
            "users": users,
            "tag_marked": tag_marked,
            "newmedia": newmedia,
            "total_docs": total_docs,
            "convert_result": convert_result,
            "fix_result": fix_result,
            "action_result": action_result,
        },
    )
