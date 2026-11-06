"""旧 Access 数据迁移的业务层（不依赖 request / HTTP）。

旧的「数据迁移体检」页面把结构探测、数据转换、doc_old 迁入与无主指定都写在
`core/migrate_views.py` 里；命令化（`manage.py migratelegacy`）后需要同一套逻辑
既能被页面调用，也能被 CLI 调用。本模块因此只做业务与 SQL，返回普通 dict；
页面层只保留权限、`require_POST` 与 JSON 契约的薄包装。

原则与旧实现一致：
- doc_old 迁入是「单行事务」（稿件 + 绑定 + 台账一起提交，失败整行回滚）；
- 台账（doc_old_map）由 migrations 建表，命令侧不执行任何 DDL；页面侧为兼容
  老库仍可显式要求补建（`ensure_map_table=True`）；
- 主记者自愈/绑定补全使用参数化 SQL 与明确计数，不做静默容错。
"""

from __future__ import annotations

from datetime import datetime

from django.db import connection, transaction

from core.common import user_exists
from core.doclist import next_doc_id
from core.models import Doc, DocReporter, OAUser


def quote(name: str) -> str:
    """按当前后端引用标识符（PG 的大小写敏感列名必须加双引号）。

    旧库列名是 `Reporter`/`DocTitle` 这类驼峰；MySQL 不区分大小写，裸写能过，
    PostgreSQL 会把未引用的标识符折叠成小写。所有裸 SQL 的驼峰列一律经这里引用。
    """
    return connection.ops.quote_name(name)


# 兼容旧页面里的私有名；新代码用 quote()。
_q = quote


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

# doc_old 是从旧 ASP 库带来的表：列名/存在性不完全固定，按实际列引用。
OLD_REQUIRED_COLUMNS = ("DocTitle", "DocContent", "DocData", "Reporter")
OLD_OPTIONAL_COLUMNS = ("gjdata", "modder", "modtime", "status", "type")


def probe_structure():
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


def missing_structure(columns: set, tables: set) -> list[str]:
    """必要结构缺失项；doc_old 是旧库源表，不作为硬性缺失。"""
    missing = [label for label, table, column in STRUCT_CHECKS
               if (table, column) not in columns]
    missing += ["%s 表" % t for t in STRUCT_TABLES
                if t not in tables and t != "doc_old"]
    return missing


def fix_structure(columns: set, tables: set) -> list[str]:
    """补齐缺失结构；返回失败说明（空列表=全部成功/无需补建）。"""
    errors: list[str] = []
    if connection.vendor == "postgresql":
        # PG 的 DDL 由 core/migrations 管理；本页不再执行 MariaDB 方言的 ALTER
        # （mediumtext / ENGINE=InnoDB / ADD COLUMN IF NOT EXISTS 的旧写法）。
        missing = missing_structure(columns, tables)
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


def probe_data() -> dict:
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
    _, _, tables = probe_structure()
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


def convert_data(dry_run: bool = False) -> dict:
    """清理悬空绑定、补齐/自愈主记者、按台账回挂旧记者。

    dry_run=True 时只返回 before 计数，不写库。
    """
    result = {"ok": True, "dry_run": dry_run, "orphan": -1, "binding": -1,
              "heal": -1, "reattach": -1, "errors": []}
    _, _, tables = probe_structure()
    if "doc_reporters" not in tables:
        result.update({"ok": False, "error": "structure_missing",
                       "msg": "doc_reporters 表不存在，无法执行记者绑定修复"})
        return result
    rep = _q("Reporter")
    before = probe_data()
    result["before"] = before
    if dry_run:
        # 只报告「将要处理」的 before 计数，不触碰任何表。
        result["orphan"] = before["bind_orphan"]
        result["binding"] = before["bind_missing"]
        result["heal"] = before["rep_heal"]
        if "doc_old_map" in tables:
            result["reattach"] = before["rep_bad"]
        return result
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
        after = probe_data()
        result["after"] = after
        result["orphan"] = max(0, before["bind_orphan"] - after["bind_orphan"])
        result["binding"] = max(0, before["bind_missing"] - after["bind_missing"])
        result["heal"] = max(0, before["rep_heal"] - after["rep_heal"])
        if "doc_old_map" in tables:
            result["reattach"] = max(0, before["rep_bad"] - after["rep_bad"])
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(str(exc))
    return result


def old_columns() -> set[str]:
    schema = "current_schema()" if connection.vendor == "postgresql" else "DATABASE()"
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA=" + schema + " AND TABLE_NAME='doc_old'"
        )
        return {row[0] for row in cur.fetchall()}


def select_legacy_columns(columns: set[str]) -> tuple[list[str], list[str]]:
    """按 doc_old 实际列返回 (必需列, 可选列)；缺列时降级而不是报错。

    纯函数，不连库：CLI 的参数预检与单测直接复用。
    """
    names = [name for name in OLD_REQUIRED_COLUMNS if name in columns]
    optional = [name for name in OLD_OPTIONAL_COLUMNS if name in columns]
    return names, optional


def legacy_datetime(raw):
    """Access/旧库日期转 datetime；无法识别时返回 None（与旧页面口径一致）。"""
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


# 旧页面里的私有名，保留别名避免行为漂移。
_cdb = legacy_datetime


def old_stats() -> dict:
    _, _, tables = probe_structure()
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
    old_cols = old_columns()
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


def _ensure_map_table() -> None:
    """兼容老库：doc_old_map 缺失时按旧实现补建（命令侧不调用）。"""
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


def _count_pending() -> int:
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM doc_old o WHERE NOT EXISTS ("
            "SELECT 1 FROM doc_old_map m WHERE m.old_id=o.id)"
        )
        return int(cur.fetchone()[0])


def _import_failure(error: str, msg: str) -> dict:
    return {"ok": False, "error": error, "msg": msg,
            "migrated": 0, "remaining": 0, "planned": None,
            "errors": [], "batches": []}


def import_old(batch: int = 200, until_empty: bool = False, dry_run: bool = False,
               limit: int | None = None, ensure_map_table: bool = False,
               on_batch=None) -> dict:
    """doc_old → doc，逐行事务并写 doc_old_map 台账（幂等，可重跑）。

    - `limit`：本次最多迁入行数（配合 while 循环按批扣减）；
    - `until_empty`：循环直到没有待迁行；
    - `dry_run`：只统计待迁数量，不写库；
    - `ensure_map_table`：页面兼容老库用；CLI 必须为 False（DDL 归 migrations）。
    """
    if batch <= 0:
        return _import_failure("bad_argument", "--batch 必须为正整数")
    if limit is not None and limit <= 0:
        return _import_failure("bad_argument", "--limit 必须为正整数")
    _, _, tables = probe_structure()
    if "doc_old" not in tables:
        return _import_failure(
            "doc_old_missing",
            "doc_old 表不存在（旧库尚未把数据带入本库，无法迁入）")
    if "doc_old_map" not in tables:
        if not ensure_map_table:
            return _import_failure(
                "map_missing", "doc_old_map 台账表不存在（请先执行 migrate 建表）")
        try:
            _ensure_map_table()
        except Exception as exc:  # noqa: BLE001
            return _import_failure("map_create_failed", f"创建台账表失败：{exc}")
        tables = tables | {"doc_old_map"}

    columns = old_columns()
    select_names, optional = select_legacy_columns(columns)
    if not select_names:
        return _import_failure(
            "columns_missing",
            "doc_old 缺少必要列（DocTitle/DocContent/DocData/Reporter）")
    select_exprs = [_q(name) for name in select_names + optional]

    if dry_run:
        pending = _count_pending()
        planned = min(pending, limit) if limit is not None else pending
        return {"ok": True, "dry_run": True, "migrated": 0,
                "remaining": pending, "planned": planned,
                "errors": [], "batches": []}

    errors: list[str] = []
    batches: list[dict] = []
    total_migrated = 0
    batch_index = 0
    while True:
        current_batch = batch
        if limit is not None:
            left = limit - total_migrated
            if left <= 0:
                break
            current_batch = min(batch, left)
        with connection.cursor() as cur:
            cur.execute(
                "SELECT id FROM doc_old o WHERE NOT EXISTS ("
                "SELECT 1 FROM doc_old_map m WHERE m.old_id=o.id) "
                "ORDER BY id LIMIT %s",
                [current_batch],
            )
            old_ids = [int(row[0]) for row in cur.fetchall()]
        if not old_ids:
            break

        batch_migrated = 0
        batch_errors: list[str] = []
        for old_id in old_ids:
            try:
                with transaction.atomic():
                    with connection.cursor() as cur:
                        cur.execute(
                            "SELECT " + ",".join(select_exprs)
                            + " FROM doc_old WHERE id=%s", [old_id])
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
                                legacy_datetime(values.get("DocData")),
                                legacy_datetime(values.get("gjdata")),
                                reporter,
                                modder,
                                legacy_datetime(values.get("modtime")),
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
                batch_migrated += 1
            except Exception as exc:  # noqa: BLE001
                # 失败行不写台账，下次重跑会再次尝试；错误只保留前 5 条避免刷屏。
                message = f"doc_old #{old_id}：{exc}"
                batch_errors.append(message)
                if len(errors) < 5:
                    errors.append(message)

        total_migrated += batch_migrated
        batch_index += 1
        remaining = _count_pending()
        info = {"batch": batch_index, "migrated": batch_migrated,
                "remaining": remaining, "errors": batch_errors}
        batches.append(info)
        if on_batch:
            on_batch(info)
        if not until_empty:
            break
        if batch_migrated == 0:
            # 整批都失败/无行可取时停止，避免死循环；remaining 与 errors 已回传。
            break

    return {"ok": True, "dry_run": False, "migrated": total_migrated,
            "remaining": _count_pending(), "planned": None,
            "errors": errors, "batches": batches}


def unowned_doc_ids(limit: int = 500, include_invalid: bool = True) -> list[int]:
    """Reporter 为 NULL/0（可选：指向不存在的用户）的稿件 id，按 id 升序。"""
    rep = _q("Reporter")
    condition = "(d.{r} IS NULL OR d.{r}=0)".format(r=rep)
    if include_invalid:
        condition += " OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.{r})".format(r=rep)
    with connection.cursor() as cur:
        cur.execute(
            "SELECT d.id FROM doc d WHERE " + condition + " ORDER BY d.id LIMIT %s",
            [int(limit)],
        )
        return [int(row[0]) for row in cur.fetchall()]


def count_unowned(include_invalid: bool = True) -> int:
    rep = _q("Reporter")
    condition = "(d.{r} IS NULL OR d.{r}=0)".format(r=rep)
    if include_invalid:
        condition += " OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.{r})".format(r=rep)
    with connection.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM doc d WHERE " + condition)
        return int(cur.fetchone()[0])


def count_unbound_unowned(reporter_id: int) -> int:
    """无主（含 Reporter 指向不存在用户）且尚未绑定到该记者的稿件数。"""
    rep = _q("Reporter")
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM doc d WHERE (d.{r} IS NULL OR d.{r}=0 "
            "OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.{r})) "
            "AND NOT EXISTS (SELECT 1 FROM doc_reporters x "
            "WHERE x.doc_id=d.id AND x.user_id=%s)".format(r=rep),
            [reporter_id],
        )
        return int(cur.fetchone()[0])


def assign_reporters(doc_ids: list[int], user_ids: list[int], *,
                     include_invalid: bool = False, dry_run: bool = False) -> dict:
    """给指定稿件指定主记者（第一个 user_id），并为这批 user 补绑定。

    移植页面 `migrate_assign`：只改 Reporter 为 NULL/0（`include_invalid=True` 时
    还包含指向不存在用户的稿件），已有主记者的稿件不动。
    """
    if not doc_ids or not user_ids:
        return {"ok": False, "msg": "未提供有效的稿件或记者清单",
                "assigned": 0, "bound": 0}
    if len(doc_ids) > 500:
        return {"ok": False, "msg": "单批最多指定 500 篇，请分批执行",
                "assigned": 0, "bound": 0}
    valid_users = set(OAUser.objects.filter(id__in=user_ids).values_list("id", flat=True))
    missing = [str(uid) for uid in user_ids if uid not in valid_users]
    if missing:
        return {"ok": False, "msg": f"记者ID {','.join(missing)} 在用户表中不存在",
                "assigned": 0, "bound": 0}
    main_uid = user_ids[0]
    rep = _q("Reporter")
    in_docs = ",".join(["%s"] * len(doc_ids))
    # 整个条件必须带外层括号：否则 `id IN (...) AND (A OR B) OR C` 会因
    # AND/OR 优先级把不在清单里的悬空 Reporter 也更新掉。
    condition = "((d.{r} IS NULL OR d.{r}=0)".format(r=rep)
    if include_invalid:
        condition += (" OR NOT EXISTS (SELECT 1 FROM oauser u WHERE u.id=d.{r})"
                      .format(r=rep))
    condition += ")"
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM doc d WHERE d.id IN (" + in_docs + ") AND " + condition,
            doc_ids,
        )
        before_unassigned = int(cur.fetchone()[0])
        cur.execute(
            "SELECT COUNT(*) FROM doc_reporters WHERE doc_id IN (" + in_docs + ")",
            doc_ids,
        )
        before_bind = int(cur.fetchone()[0])
        if dry_run:
            cur.execute(
                "SELECT COUNT(*) FROM doc d WHERE d.id IN (" + in_docs + ") "
                "AND " + condition + " AND NOT EXISTS ("
                "SELECT 1 FROM doc_reporters x WHERE x.doc_id=d.id AND x.user_id=%s)",
                [*doc_ids, main_uid],
            )
            would_bind = int(cur.fetchone()[0])
            return {"ok": True, "dry_run": True,
                    "assigned": before_unassigned, "bound": would_bind,
                    "before_unassigned": before_unassigned,
                    "before_bind": before_bind}
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE doc d SET {r}=%s WHERE d.id IN ({ids}) AND ".format(
                    r=rep, ids=in_docs) + condition,
                [main_uid, *doc_ids],
            )
            for uid in user_ids:
                cur.execute(
                    "INSERT INTO doc_reporters (doc_id,user_id) "
                    "SELECT d.id,%s FROM doc d WHERE d.id IN ({ids}) "
                    "AND d.{r}=%s AND NOT EXISTS ("
                    "SELECT 1 FROM doc_reporters x WHERE x.doc_id=d.id AND x.user_id=%s)"
                    .format(ids=in_docs, r=rep),
                    [uid, *doc_ids, main_uid, uid],
                )
            cur.execute(
                "SELECT COUNT(*) FROM doc d WHERE d.id IN (" + in_docs + ") AND " + condition,
                doc_ids,
            )
            after_unassigned = int(cur.fetchone()[0])
            cur.execute(
                "SELECT COUNT(*) FROM doc_reporters WHERE doc_id IN (" + in_docs + ")",
                doc_ids,
            )
            after_bind = int(cur.fetchone()[0])
    return {"ok": True, "dry_run": False,
            "assigned": before_unassigned - after_unassigned,
            "bound": after_bind - before_bind,
            "before_unassigned": before_unassigned,
            "before_bind": before_bind}


def status() -> dict:
    """只读体检：结构 + 数据 + doc_old 统计（doc_old 缺失不是错误）。"""
    checks, columns, tables = probe_structure()
    missing = missing_structure(columns, tables)
    data = probe_data()
    legacy = old_stats()
    result = {
        "ok": True,
        "engine": connection.vendor,
        "structure": {"checks": checks, "missing": missing,
                      "structure_ok": not missing},
        "data": data,
        "doc_old": legacy,
        "doc_count": Doc.objects.count(),
    }
    if not legacy["exists"]:
        result["message"] = ("doc_old 表不存在：旧库迁入不可用；"
                             "结构与其他体检项正常")
    return result
