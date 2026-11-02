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
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from core.decorators import role_required
from core.models import Doc, OAUser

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
    with connection.cursor() as cur:
        cur.execute(
            "SELECT TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE()"
        )
        columns = {(row[0], row[1]) for row in cur.fetchall()}
        cur.execute(
            "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA=DATABASE()"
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
    total = Doc.objects.count()
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM doc d WHERE d.Reporter IS NOT NULL AND d.Reporter <> 0 "
            "AND EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.Reporter)"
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
            "SELECT COUNT(*) FROM doc d INNER JOIN oauser u ON u.id=d.Reporter "
            "WHERE d.Reporter > 0 AND NOT EXISTS ("
            "SELECT 1 FROM doc_reporters dr WHERE dr.doc_id=d.id AND dr.user_id=d.Reporter)"
        )
        result["bind_missing"] = int(cur.fetchone()[0])
        cur.execute(
            "SELECT COUNT(*) FROM doc d "
            "WHERE (d.Reporter IS NULL OR d.Reporter=0 "
            "OR NOT EXISTS (SELECT 1 FROM oauser u2 WHERE u2.id=d.Reporter)) "
            "AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id=d.id)"
        )
        result["rep_heal"] = int(cur.fetchone()[0])
    return result


def _convert_data() -> dict:
    result = {"orphan": -1, "binding": -1, "heal": -1, "reattach": -1, "errors": []}
    _, _, tables = _probe_structure()
    if "doc_reporters" not in tables:
        return result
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
                    "SELECT d.id, d.Reporter FROM doc d INNER JOIN oauser u ON u.id=d.Reporter "
                    "WHERE d.Reporter > 0 AND NOT EXISTS ("
                    "SELECT 1 FROM doc_reporters dr WHERE dr.doc_id=d.id AND dr.user_id=d.Reporter)"
                )
                cur.execute(
                    "UPDATE doc d SET d.Reporter=("
                    "SELECT MIN(dr.user_id) FROM doc_reporters dr WHERE dr.doc_id=d.id) "
                    "WHERE (d.Reporter IS NULL OR d.Reporter=0 "
                    "OR NOT EXISTS (SELECT 1 FROM oauser u2 WHERE u2.id=d.Reporter)) "
                    "AND EXISTS (SELECT 1 FROM doc_reporters dr2 WHERE dr2.doc_id=d.id)"
                )
                if "doc_old_map" in tables:
                    cur.execute(
                        "UPDATE doc d INNER JOIN doc_old_map m ON m.doc_id=d.id "
                        "SET d.Reporter=m.old_reporter "
                        "WHERE (d.Reporter IS NULL OR d.Reporter=0) "
                        "AND m.old_reporter > 0 "
                        "AND EXISTS (SELECT 1 FROM oauser u WHERE u.id=m.old_reporter)"
                    )
                    cur.execute(
                        "INSERT INTO doc_reporters (doc_id, user_id) "
                        "SELECT d.id, d.Reporter FROM doc d INNER JOIN doc_old_map m ON m.doc_id=d.id "
                        "WHERE d.Reporter > 0 AND NOT EXISTS ("
                        "SELECT 1 FROM doc_reporters dr WHERE dr.doc_id=d.id AND dr.user_id=d.Reporter)"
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
    with connection.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM doc_old")
        stats["total"] = int(cur.fetchone()[0])
        if "doc_old_map" in tables:
            cur.execute("SELECT COUNT(*) FROM doc_old_map")
            stats["migrated"] = int(cur.fetchone()[0])
        stats["pending"] = max(0, stats["total"] - stats["migrated"])
        cur.execute("SELECT COUNT(*) FROM doc_old WHERE DocContent IS NOT NULL AND DocContent <> ''")
        stats["filled"] = int(cur.fetchone()[0])
        if stats["pending"]:
            cur.execute(
                "SELECT COUNT(*) FROM doc_old o WHERE NOT EXISTS ("
                "SELECT 1 FROM doc_old_map m WHERE m.old_id=o.id) "
                "AND o.Reporter IS NOT NULL AND o.Reporter > 0 "
                "AND EXISTS (SELECT 1 FROM oauser u WHERE u.id=o.Reporter)"
            )
            stats["pending_ok"] = int(cur.fetchone()[0])
            stats["pending_bad"] = stats["pending"] - stats["pending_ok"]
        if "doc_old_map" in tables:
            cur.execute(
                "SELECT COUNT(*) FROM doc_old_map m INNER JOIN doc d ON d.id=m.doc_id "
                "WHERE d.Reporter IS NULL OR d.Reporter=0 "
                "OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.Reporter)"
            )
            stats["fix_count"] = int(cur.fetchone()[0])
            if stats["fix_count"]:
                cur.execute(
                    "SELECT m.doc_id, d.DocTitle, m.old_reporter FROM doc_old_map m "
                    "INNER JOIN doc d ON d.id=m.doc_id "
                    "WHERE d.Reporter IS NULL OR d.Reporter=0 "
                    "OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.Reporter) "
                    "ORDER BY m.doc_id DESC LIMIT 20"
                )
                stats["fix_rows"] = [
                    {"doc_id": row[0], "title": row[1] or "", "old_reporter": row[2] or 0}
                    for row in cur.fetchall()
                ]
    return stats


def _next_free_id() -> int:
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COALESCE((SELECT MIN(g.gap) FROM ("
            "SELECT a.id + 1 AS gap FROM doc a LEFT JOIN doc b ON b.id=a.id+1 WHERE b.id IS NULL "
            "UNION ALL SELECT 1 AS gap FROM (SELECT 1 AS one) x "
            "WHERE NOT EXISTS (SELECT 1 FROM doc WHERE id=1)"
            ") g), (SELECT COALESCE(MAX(id),0)+1 FROM doc))"
        )
        return int(cur.fetchone()[0])


def _old_columns() -> set[str]:
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='doc_old'"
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


def _user_exists(uid: int) -> bool:
    return uid > 0 and OAUser.objects.filter(pk=uid).exists()


@require_POST
@role_required()
def migrate_oldmig(request):
    if request.user.role != "admin":
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    _, _, tables = _probe_structure()
    if "doc_old" not in tables:
        return JsonResponse({"ok": False, "msg": "doc_old 表不存在"}, status=400)
    if (request.POST.get("go") or "") != "1":
        return JsonResponse({"ok": False, "msg": "请求无效"}, status=400)
    if "doc_old_map" not in tables:
        try:
            with connection.cursor() as cur:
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
    select_cols = ["DocTitle", "DocContent", "DocData", "Reporter"]
    optional = []
    for name in ("gjdata", "modder", "modtime", "status", "type"):
        if name in cols:
            optional.append(name)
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
                    select_sql = "SELECT " + ",".join(select_cols + optional) + " FROM doc_old WHERE id=%s"
                    cur.execute(select_sql, [old_id])
                    row = cur.fetchone()
                if row is None:
                    continue
                values = dict(zip(select_cols + optional, row))
                reporter_raw = int(values.get("Reporter") or 0)
                reporter = reporter_raw if _user_exists(reporter_raw) else None
                modder_raw = int(values.get("modder") or 0) if "modder" in values else 0
                modder = modder_raw if _user_exists(modder_raw) else None
                status = int(values.get("status") or 0) if "status" in values else 0
                status = status if status in (0, 1, 2) else 0
                dtype = int(values.get("type") or 0) if "type" in values else 0
                dtype = dtype if dtype in (0, 1) else 0
                new_id = _next_free_id()
                with connection.cursor() as cur:
                    cur.execute(
                        "INSERT INTO doc (id, DocTitle, DocContent, Docdata, gjdata, Reporter, "
                        "modder, modtime, status, type) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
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
                        cur.execute(
                            "INSERT INTO doc_reporters (doc_id,user_id) VALUES (%s,%s) "
                            "ON DUPLICATE KEY UPDATE user_id=user_id",
                            [new_id, reporter],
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


def _parse_ids(raw: str) -> list[int]:
    values = []
    for chunk in (raw or "").split(","):
        chunk = chunk.strip()
        if not chunk.isdigit():
            continue
        value = int(chunk)
        if value > 0 and value not in values:
            values.append(value)
    return values


@require_POST
@role_required()
def migrate_assign(request):
    if request.user.role != "admin":
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    docs = _parse_ids(request.POST.get("docs") or "")
    users = _parse_ids(request.POST.get("users") or "")
    if not docs or not users:
        return JsonResponse({"ok": False, "msg": "未提供有效的稿件或记者清单"})
    if len(docs) > 500:
        return JsonResponse({"ok": False, "msg": "单批最多指定 500 篇，请分批执行"})
    valid_users = set(OAUser.objects.filter(id__in=users).values_list("id", flat=True))
    missing = [str(uid) for uid in users if uid not in valid_users]
    if missing:
        return JsonResponse({"ok": False, "msg": f"记者ID {','.join(missing)} 在用户表中不存在"})
    main_uid = users[0]
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM doc WHERE id IN (" + ",".join(["%s"] * len(docs)) + ") "
                "AND (Reporter IS NULL OR Reporter=0)",
                docs,
            )
            before_unassigned = int(cur.fetchone()[0])
            cur.execute(
                "SELECT COUNT(*) FROM doc_reporters WHERE doc_id IN (" + ",".join(["%s"] * len(docs)) + ")",
                docs,
            )
            before_bind = int(cur.fetchone()[0])
            cur.execute(
                "UPDATE doc SET Reporter=%s WHERE id IN (" + ",".join(["%s"] * len(docs)) + ") "
                "AND (Reporter IS NULL OR Reporter=0)",
                [main_uid, *docs],
            )
            for uid in users:
                cur.execute(
                    "INSERT INTO doc_reporters (doc_id,user_id) "
                    "SELECT d.id,%s FROM doc d WHERE d.id IN (" + ",".join(["%s"] * len(docs)) + ") "
                    "AND d.Reporter=%s AND NOT EXISTS ("
                    "SELECT 1 FROM doc_reporters x WHERE x.doc_id=d.id AND x.user_id=%s)",
                    [uid, *docs, main_uid, uid],
                )
            cur.execute(
                "SELECT COUNT(*) FROM doc WHERE id IN (" + ",".join(["%s"] * len(docs)) + ") "
                "AND (Reporter IS NULL OR Reporter=0)",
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
    if request.user.role != "admin":
        return redirect("/docs/?denied=area")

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
    users = list(OAUser.objects.order_by("id").values("id", "username", "urole"))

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
