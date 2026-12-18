"""数据库可移植性工具：结构盘点、一致性快照、跨引擎恢复与无损校验。

背景
====
现有库源自 ASP 时代（Access → MariaDB 后扩展），表结构并非 Django 生成：
所有模型 `managed=False`，DDL 由 `install/dbindex/docstorage`
三个管理命令手工维护。迁移目标是「Django 原生用法（migrations + managed
模型）+ PostgreSQL」，本模块承担迁移前必须做的两件事：

1. **取证**（`audit`）：把「库里的真实结构」与「模型声明的结构」逐项对齐，
   并标出换引擎时的阻塞项（生成列、FULLTEXT、AUTO_INCREMENT、排序规则…）。
   只读，可在生产库上直接跑。
2. **演练**（`snapshot` / `restore` / `verify`）：用一致性快照把数据导出成
   与引擎无关的 JSONL + 清单（每表行数、逐行编码后的 SHA-256），再灌进
   PostgreSQL/SQLite——恢复后重新计算校验和，用**同一套编码**比对，证明
   「2 万条数据无损」。生成列在目标库按等价表达式重算，再与源库逐行比对，
   避免「看起来行数对、内容已变形」。

设计约束
========
- 源库只读：`audit`/`snapshot` 不写源库，可在生产上执行（建议低峰）。
- 快照带一致点：InnoDB 记录在单个 `REPEATABLE READ + CONSISTENT SNAPSHOT`
  事务里读出，避免「读到一半有人保存稿件」。
- 编码与类型在清单里固化：目标端的表结构由源库元数据**机械映射**得出，
  不另写一份手抄 DDL，避免两边漂移。
- 不假装通用：PostgreSQL/SQLite 的差异（生成列表达式、排序规则、
  FULLTEXT 替代）在 `audit`/`restore` 里显式报告，不静默吞掉。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from django.db import connection

SNAPSHOT_FORMAT = "oa-dbport/1"
# 旧站探针表、Django 内建表不属于"业务数据"，默认不迁移
SKIP_PREFIXES = ("_", "django_", "sqlite_", "pg_")


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def q_pg(name: str) -> str:
    """PostgreSQL 标识符：双引号 + 内嵌双引号翻倍（保留旧库大小写）。"""
    return '"' + name.replace('"', '""') + '"'


def q_my(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _rows(sql: str, params=None):
    with connection.cursor() as cur:
        cur.execute(sql, params or [])
        return cur.fetchall()


def _scalar(sql: str, params=None):
    rows = _rows(sql, params)
    return rows[0][0] if rows else None


# ---------------------------------------------------------------------------
# 结构元数据
# ---------------------------------------------------------------------------

@dataclass
class Column:
    name: str
    ordinal: int
    data_type: str            # information_schema.DATA_TYPE（longtext/int/datetime…）
    column_type: str          # COLUMN_TYPE（longtext / int(11) / varchar(20)…）
    nullable: bool
    default: str | None
    extra: str = ""
    genexpr: str | None = None
    charset: str | None = None
    collation: str | None = None

    @property
    def generated(self) -> bool:
        return bool(self.genexpr) or "GENERATED" in (self.extra or "").upper()

    @property
    def auto(self) -> bool:
        return "auto_increment" in (self.extra or "").lower()

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "ordinal": self.ordinal,
            "data_type": self.data_type,
            "column_type": self.column_type,
            "nullable": self.nullable,
            "default": self.default,
            "extra": self.extra,
            "genexpr": self.genexpr,
            "charset": self.charset,
            "collation": self.collation,
            "generated": self.generated,
            "auto": self.auto,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Column":
        return cls(
            name=d["name"], ordinal=d.get("ordinal", 0),
            data_type=d.get("data_type", ""), column_type=d.get("column_type", ""),
            nullable=d.get("nullable", True), default=d.get("default"),
            extra=d.get("extra", ""), genexpr=d.get("genexpr"),
            charset=d.get("charset"), collation=d.get("collation"),
        )


@dataclass
class Index:
    name: str
    unique: bool
    kind: str                 # BTREE / FULLTEXT / HASH
    columns: list[str]

    def to_dict(self) -> dict:
        return {"name": self.name, "unique": self.unique, "kind": self.kind,
                "columns": self.columns}

    @classmethod
    def from_dict(cls, d: dict) -> "Index":
        return cls(d["name"], d.get("unique", False), d.get("kind", "BTREE"),
                   list(d.get("columns", [])))


@dataclass
class ForeignKey:
    name: str
    columns: list[str]
    ref_table: str
    ref_columns: list[str]
    on_delete: str = "NO ACTION"
    on_update: str = "NO ACTION"

    def to_dict(self) -> dict:
        return {"name": self.name, "columns": self.columns,
                "ref_table": self.ref_table, "ref_columns": self.ref_columns,
                "on_delete": self.on_delete, "on_update": self.on_update}

    @classmethod
    def from_dict(cls, d: dict) -> "ForeignKey":
        return cls(d["name"], list(d["columns"]), d["ref_table"],
                   list(d["ref_columns"]), d.get("on_delete", "NO ACTION"),
                   d.get("on_update", "NO ACTION"))


@dataclass
class TableMeta:
    name: str
    columns: list[Column]
    pk: list[str] = field(default_factory=list)
    indexes: list[Index] = field(default_factory=list)
    fks: list[ForeignKey] = field(default_factory=list)
    auto_increment: int | None = None
    row_count: int = 0
    # 快照/校验字段
    stored_digest: str = ""
    full_digest: str = ""
    stored_columns: list[str] = field(default_factory=list)
    nul_texts: int = 0

    @property
    def stored(self) -> list[Column]:
        return [c for c in self.columns if not c.generated]

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "columns": [c.to_dict() for c in self.columns],
            "pk": self.pk,
            "indexes": [i.to_dict() for i in self.indexes],
            "fks": [f.to_dict() for f in self.fks],
            "auto_increment": self.auto_increment,
            "row_count": self.row_count,
            "stored_digest": self.stored_digest,
            "full_digest": self.full_digest,
            "stored_columns": self.stored_columns,
            "nul_texts": self.nul_texts,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TableMeta":
        return cls(
            name=d["name"],
            columns=[Column.from_dict(c) for c in d.get("columns", [])],
            pk=list(d.get("pk", [])),
            indexes=[Index.from_dict(i) for i in d.get("indexes", [])],
            fks=[ForeignKey.from_dict(f) for f in d.get("fks", [])],
            auto_increment=d.get("auto_increment"),
            row_count=d.get("row_count", 0),
            stored_digest=d.get("stored_digest", ""),
            full_digest=d.get("full_digest", ""),
            stored_columns=list(d.get("stored_columns", [])),
            nul_texts=d.get("nul_texts", 0),
        )


def list_tables(exclude: tuple[str, ...] = ()) -> list[str]:
    rows = _rows(
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_TYPE='BASE TABLE' "
        "ORDER BY TABLE_NAME")
    out = []
    for (name,) in rows:
        if name.startswith(SKIP_PREFIXES) or name in exclude:
            continue
        out.append(name)
    return out


def introspect_table(name: str) -> TableMeta:
    cols = []
    for row in _rows(
            "SELECT COLUMN_NAME, ORDINAL_POSITION, DATA_TYPE, COLUMN_TYPE, "
            "IS_NULLABLE, COLUMN_DEFAULT, EXTRA, GENERATION_EXPRESSION, "
            "CHARACTER_SET_NAME, COLLATION_NAME "
            "FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s "
            "ORDER BY ORDINAL_POSITION", [name]):
        (cname, pos, dtype, ctype, nullable, default, extra, genexpr,
         charset, collation) = row
        cols.append(Column(
            name=cname, ordinal=int(pos), data_type=(dtype or "").lower(),
            column_type=(ctype or "").lower(), nullable=(nullable == "YES"),
            default=default, extra=extra or "",
            genexpr=(genexpr or None), charset=charset, collation=collation))

    # 主键与索引（一次查完，按 index_name 聚合，保留列顺序）
    idx_rows = _rows(
        "SELECT INDEX_NAME, NON_UNIQUE, INDEX_TYPE, COLUMN_NAME, SEQ_IN_INDEX "
        "FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s "
        "ORDER BY INDEX_NAME, SEQ_IN_INDEX", [name])
    grouped: dict[str, dict] = {}
    for iname, non_unique, itype, cname, seq in idx_rows:
        g = grouped.setdefault(iname, {"unique": int(non_unique) == 0,
                                       "kind": (itype or "BTREE").upper(),
                                       "cols": []})
        g["cols"].append(cname)
    pk = grouped.pop("PRIMARY", {}).get("cols", [])
    indexes = [Index(n, g["unique"], g["kind"], g["cols"])
               for n, g in grouped.items()]

    # 外键（含删除/更新规则）
    fks: dict[str, ForeignKey] = {}
    for row in _rows(
            "SELECT k.CONSTRAINT_NAME, k.COLUMN_NAME, k.REFERENCED_TABLE_NAME, "
            "k.REFERENCED_COLUMN_NAME, r.DELETE_RULE, r.UPDATE_RULE, "
            "k.ORDINAL_POSITION "
            "FROM information_schema.KEY_COLUMN_USAGE k "
            "JOIN information_schema.REFERENTIAL_CONSTRAINTS r "
            "  ON r.CONSTRAINT_SCHEMA=k.CONSTRAINT_SCHEMA "
            " AND r.CONSTRAINT_NAME=k.CONSTRAINT_NAME "
            "WHERE k.TABLE_SCHEMA=DATABASE() AND k.TABLE_NAME=%s "
            "  AND k.REFERENCED_TABLE_NAME IS NOT NULL "
            "ORDER BY k.CONSTRAINT_NAME, k.ORDINAL_POSITION", [name]):
        (fk_name, cname, ref_table, ref_col, on_delete, on_update, _pos) = row
        fk = fks.setdefault(fk_name, ForeignKey(
            name=fk_name, columns=[], ref_table=ref_table, ref_columns=[],
            on_delete=on_delete or "NO ACTION",
            on_update=on_update or "NO ACTION"))
        fk.columns.append(cname)
        fk.ref_columns.append(ref_col)

    auto_inc = _scalar(
        "SELECT AUTO_INCREMENT FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s", [name])
    row_count = int(_scalar("SELECT COUNT(*) FROM %s" % q_my(name)) or 0)
    return TableMeta(name=name, columns=cols, pk=pk, indexes=indexes,
                     fks=list(fks.values()),
                     auto_increment=int(auto_inc) if auto_inc is not None else None,
                     row_count=row_count)


# ---------------------------------------------------------------------------
# 与引擎无关的取值编码
# ---------------------------------------------------------------------------

def encode(value):
    """把驱动返回的值编码成可跨引擎比较的 JSON 结构。

    为什么要带类型标记：MariaDB 的 bit(1) 返回 b'\\x00'，PostgreSQL 的
    boolean 返回 False；numeric 在两边都是 Decimal，但文本列可能是 str。
    只有归一化之后，源库与目标库算出的 SHA-256 才有可比性。
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return {"i": int(value)}
    if isinstance(value, int):
        return {"i": value}
    if isinstance(value, float):
        return {"f": repr(value)}
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if len(raw) == 1:            # bit(1)
            return {"i": raw[0]}
        return {"b": raw.hex()}
    if isinstance(value, Decimal):
        return {"d": format(value, "f")}
    if isinstance(value, datetime):
        return {"dt": value.strftime("%Y-%m-%d %H:%M:%S.%f")}
    if isinstance(value, date):
        return {"date": value.isoformat()}
    if isinstance(value, str):
        return {"s": value}
    return {"s": str(value)}


def decode(value, col: Column | None = None):
    """encode() 的逆过程，返回 psycopg 能直接适配的 Python 值。"""
    if value is None:
        return None
    if "i" in value:
        val = int(value["i"])
        if col is not None and col.data_type == "bit":
            return bool(val)
        return val
    if "f" in value:
        return float(value["f"])
    if "d" in value:
        return Decimal(value["d"])
    if "dt" in value:
        return datetime.strptime(value["dt"], "%Y-%m-%d %H:%M:%S.%f")
    if "date" in value:
        return date.fromisoformat(value["date"])
    if "b" in value:
        return bytes.fromhex(value["b"])
    return value.get("s")


def _payload(values: list) -> bytes:
    return json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def row_encoder(columns: list[Column]):
    """返回 (encode_row, digest_bytes)，一次编码行内所有列。"""
    def encode_row(row) -> tuple[list, bytes]:
        enc = [encode(v) for v in row]
        return enc, _payload(enc)
    return encode_row


def _nul_count(enc_row: list) -> int:
    return sum(1 for v in enc_row if isinstance(v, dict) and "\x00" in (v.get("s") or ""))


# ---------------------------------------------------------------------------
# 快照导出
# ---------------------------------------------------------------------------

class _SnapshotTxn:
    """InnoDB 一致性快照：整个导出过程可重复读，导出期间的新写入不可见。"""

    def __enter__(self):
        self.cur = connection.cursor()
        self.cur.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        self.cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                connection.commit()
            else:
                connection.rollback()
        finally:
            self.cur.close()


def _stream_source(table: TableMeta):
    """流式读取（SSCursor），避免把 2 万篇正文一次性读进内存。"""
    cols = ", ".join(q_my(c.name) for c in table.columns)
    order = ", ".join(q_my(c) for c in (table.pk or [table.columns[0].name]))
    sql = "SELECT %s FROM %s ORDER BY %s" % (cols, q_my(table.name), order)
    try:
        from pymysql.cursors import SSCursor
        raw = connection.connection
        cur = raw.cursor(SSCursor)
        cur.execute(sql)
        try:
            for row in cur:
                yield row
        finally:
            cur.close()
    except Exception:  # noqa: BLE001 —— SSCursor 不可用时退回普通游标
        with connection.cursor() as cur:
            cur.execute(sql)
            for row in cur.fetchall():
                yield row


def snapshot(out_dir: str | os.PathLike, tables: list[str] | None = None,
             exclude: tuple[str, ...] = (), progress=None) -> dict:
    """导出「结构 + 数据 + 校验清单」到目录，源库只读。

    `progress` 为可选输出回调（CLI 传 `self.stdout.write`）；库本身不直接打印。
    """
    out = Path(out_dir)
    (out / "data").mkdir(parents=True, exist_ok=True)
    names = tables or list_tables(exclude=tuple(exclude))
    manifest = {
        "format": SNAPSHOT_FORMAT,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": {
            "engine": "mariadb",
            "version": _scalar("SELECT VERSION()"),
            "database": connection.settings_dict["NAME"],
            "charset": _scalar("SELECT @@character_set_database"),
            "collation": _scalar("SELECT @@collation_database"),
        },
        "tables": [],
        "totals": {"tables": 0, "rows": 0},
    }

    started = time.time()
    with _SnapshotTxn():
        for name in names:
            t0 = time.time()
            table = introspect_table(name)
            stored_names = [c.name for c in table.stored]
            stored_idx = [i for i, c in enumerate(table.columns) if not c.generated]
            encode_row = row_encoder(table.columns)
            h_stored = hashlib.sha256()
            h_full = hashlib.sha256()
            nul = 0
            count = 0
            data_path = out / "data" / (name + ".jsonl.gz")
            with gzip.open(data_path, "wt", encoding="utf-8", compresslevel=6) as fh:
                for row in _stream_source(table):
                    enc, digest = encode_row(row)
                    h_full.update(digest)
                    h_stored.update(_payload([enc[i] for i in stored_idx]))
                    nul += _nul_count(enc)
                    fh.write(json.dumps(
                        {c.name: enc[i] for i, c in enumerate(table.columns)},
                        ensure_ascii=False, separators=(",", ":")) + "\n")
                    count += 1
            table.row_count = count
            table.stored_columns = stored_names
            table.stored_digest = h_stored.hexdigest()
            table.full_digest = h_full.hexdigest()
            table.nul_texts = nul
            manifest["tables"].append(table.to_dict())
            manifest["totals"]["rows"] += count
            if progress is not None:
                progress("  导出 %-16s %6d 行  %5.1fs%s" % (
                    name, count, time.time() - t0,
                    "  ⚠ NUL 字符 %d 行" % nul if nul else ""))

    manifest["totals"]["tables"] = len(manifest["tables"])
    manifest["elapsed_s"] = round(time.time() - started, 1)

    # 源库原始 DDL 一并留档：回滚/比对时不用再去翻生产库
    ddl = []
    for name in names:
        rows = _rows("SHOW CREATE TABLE %s" % q_my(name))
        if rows:
            ddl.append("-- %s\n%s;\n" % (name, rows[0][1]))
    (out / "schema.mariadb.sql").write_text("\n".join(ddl), encoding="utf-8")

    tmp = out / "manifest.json.tmp"
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out / "manifest.json")
    return manifest


def load_manifest(snapshot_dir: str | os.PathLike) -> dict:
    path = Path(snapshot_dir) / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != SNAPSHOT_FORMAT:
        raise ValueError("快照格式不匹配：%s（期望 %s）" %
                         (data.get("format"), SNAPSHOT_FORMAT))
    return data


# ---------------------------------------------------------------------------
# 类型映射：MariaDB → PostgreSQL / SQLite
# ---------------------------------------------------------------------------

_TEXT_TYPES = {"longtext", "mediumtext", "text", "tinytext"}


def pg_type(col: Column) -> str:
    t = col.data_type
    ct = col.column_type
    if t == "int":
        return "integer"
    if t == "bigint":
        return "bigint"
    if t in ("smallint", "tinyint"):
        return "smallint"
    if t == "mediumint":
        return "integer"
    if t == "bit":
        return "boolean"
    if t in ("varchar", "char"):
        m = re.search(r"\((\d+)\)", ct)
        return "%s(%s)" % (t, m.group(1)) if m else t
    if t in _TEXT_TYPES:
        return "text"
    if t in ("datetime", "timestamp"):
        return "timestamp without time zone"
    if t == "date":
        return "date"
    if t == "time":
        return "time without time zone"
    if t == "decimal":
        m = re.search(r"\((\d+),(\d+)\)", ct)
        return "numeric(%s,%s)" % m.groups() if m else "numeric"
    if t == "double":
        return "double precision"
    if t == "float":
        return "real"
    if t in ("blob", "mediumblob", "longblob"):
        return "bytea"
    if t == "json":
        return "jsonb"
    if t in ("enum", "set"):
        return "text"
    return "text"           # 未识别：按文本落地，由 audit 报阻塞


def _split_args(expr: str) -> list[str]:
    """按顶层逗号切分函数参数（处理引号与嵌套括号）。"""
    args, buf, depth, quote = [], [], 0, None
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                if i + 1 < len(expr) and expr[i + 1] == quote:
                    buf.append(expr[i + 1])
                    i += 2
                    continue
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    if buf:
        args.append("".join(buf).strip())
    return args


def _match_paren(expr: str, open_paren: int) -> int | None:
    """返回与 open_paren 配对的右括号下标（跳过引号内的括号）。"""
    depth, quote, i = 0, None, open_paren
    while i < len(expr):
        ch = expr[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _rewrite_regexp(expr: str) -> str:
    """递归给每个 3 参数的 regexp_replace 补 `'g'`。

    必须递归而不是"先收集 span 再倒序替换"：内层调用补参数后长度会变，
    外层 span 的右边界随之偏移，按旧下标截断会把外层的第 4 个参数吃掉
    （曾因此生成列少去尾部空格，校验和才发现）。
    """
    out, i = [], 0
    while True:
        m = re.search(r"regexp_replace\s*\(", expr[i:], re.IGNORECASE)
        if not m:
            out.append(expr[i:])
            break
        start = i + m.start()
        open_paren = i + m.end() - 1
        close = _match_paren(expr, open_paren)
        if close is None:
            out.append(expr[start:])
            break
        out.append(expr[i:start])
        args = _split_args(expr[open_paren + 1:close])
        rebuilt = ", ".join(_rewrite_regexp(a) for a in args)
        if len(args) == 3:
            rebuilt += ", 'g'"
        out.append(expr[start:open_paren + 1] + rebuilt + ")")
        i = close + 1
    return "".join(out)


# MariaDB 的 `[[:space:]]` 走 Unicode 属性，连 NBSP（U+00A0）、NEL、软连字符、
# 零宽连接符等也算空白；PostgreSQL 的 `[[:space:]]` 在 C locale 下不认这些。
# 生产快照里 DocContent 的实际 NBSP 因此只在 MariaDB 生成列被删掉，PG 会留下
# `\xa0`，verify 的「含生成列校验」就会报差异（存储列仍一致）。
PG_SPACE_CLASS = (
    r"[[:space:]　\u0085\u00A0\u00AD\u180E\u2007"
    r"\u200B\u200C\u200D\u202F\u2060\uFEFF]"
)
PG_SPACE_CLASS_NO_IDEOGRAPHIC = (
    r"[[:space:]\u0085\u00A0\u00AD\u180E\u2007"
    r"\u200B\u200C\u200D\u202F\u2060\uFEFF]"
)


def pg_generated_expr(expr: str) -> str:
    """把 MariaDB 生成列表达式改写成 PostgreSQL 等价式。

    两处差异：
    1. MariaDB 的 `regexp_replace(s, pat, repl)` 默认替换全部，PostgreSQL 默认
       只替换第一次，必须显式传第 4 个参数 `'g'`；
    2. MariaDB 的 `[[:space:]]` 比 PostgreSQL 多认 NBSP 等 Unicode 空白，必须
       显式补进字符类，否则生成列会残留 `\\xa0`（生产 verify 已实测）。
    未识别到的表达式原样返回，由调用方记录「需人工复核」。
    """
    # 反引号标识符 → 双引号：旧库列名保留大小写（DocContent），
    # PostgreSQL 不引用会折叠成小写并报 undefined column。
    out = re.sub(r"`([^`]+)`", lambda m: q_pg(m.group(1)), expr)
    out = out.replace("[[:space:]　]", PG_SPACE_CLASS)
    out = out.replace("[[:space:]]", PG_SPACE_CLASS_NO_IDEOGRAPHIC)
    return _rewrite_regexp(out)


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def pg_default(col: Column) -> str:
    d = col.default
    if d is None or col.generated:
        return ""
    if col.auto:
        return ""
    up = str(d).strip().upper()
    # MariaDB 的 information_schema 对 `DEFAULT NULL` 返回字符串 "NULL"
    if up == "NULL":
        return ""
    if up in ("CURRENT_TIMESTAMP", "CURRENT_TIMESTAMP()", "NOW()"):
        return " DEFAULT CURRENT_TIMESTAMP"
    if col.data_type == "bit":
        return " DEFAULT " + ("true" if str(d) not in ("0", "b'0'", "\x00") else "false")
    if col.data_type in ("int", "bigint", "smallint", "tinyint", "decimal",
                         "float", "double"):
        return " DEFAULT " + str(d).strip()
    return " DEFAULT " + _quote_literal(str(d))


def _sanitize(value, col: Column, stats: dict):
    """PostgreSQL 的 text/bytea 不接受 NUL；遇到时清掉并计入报告。

    MariaDB 的 longtext 允许 `\\x00`，本库实测没有，但生产数据不能假设干净。
    清掉是**有损**的，所以必须显式记数，而不是静默通过。
    """
    if isinstance(value, str) and "\x00" in value:
        stats.setdefault("nul_sanitized", 0)
        stats["nul_sanitized"] += 1
        return value.replace("\x00", "")
    return value


def create_table_sql(table: TableMeta, schema: str, identity: bool = True,
                     copy_generated: bool = False) -> str:
    parts = []
    for col in table.columns:
        if col.generated and col.genexpr and not copy_generated:
            expr = pg_generated_expr(col.genexpr)
            parts.append('%s %s GENERATED ALWAYS AS (%s) STORED'
                         % (q_pg(col.name), pg_type(col), expr))
            continue
        piece = "%s %s" % (q_pg(col.name), pg_type(col))
        if col.auto and identity:
            piece += " GENERATED BY DEFAULT AS IDENTITY"
        else:
            piece += " NOT NULL" if not col.nullable else ""
            piece += pg_default(col)
        parts.append(piece)
    if table.pk:
        parts.append("PRIMARY KEY (%s)" % ", ".join(q_pg(c) for c in table.pk))
    return 'CREATE TABLE %s.%s (\n  %s\n)' % (
        q_pg(schema), q_pg(table.name), ",\n  ".join(parts))


def _index_name_available(name: str, used: set[str]) -> str:
    base = name[:60]
    cand, n = base, 1
    while cand.lower() in used:
        n += 1
        cand = "%s_%d" % (base[:56], n)
    used.add(cand.lower())
    return cand


def create_index_sql(index: Index, table: TableMeta, schema: str,
                     used: set[str]) -> str:
    name = _index_name_available(index.name, used)
    cols = ", ".join(q_pg(c) for c in index.columns)
    return "CREATE %sINDEX %s ON %s.%s (%s)" % (
        "UNIQUE " if index.unique else "", q_pg(name), q_pg(schema),
        q_pg(table.name), cols)


def create_fk_sql(fk: ForeignKey, table: TableMeta, schema: str,
                  used: set[str]) -> str:
    name = _index_name_available(fk.name, used)
    on_delete = (fk.on_delete or "NO ACTION").upper()
    if on_delete == "NO ACTION":
        on_delete = "NO ACTION"
    return "ALTER TABLE %s.%s ADD CONSTRAINT %s FOREIGN KEY (%s) REFERENCES %s.%s (%s) ON DELETE %s" % (
        q_pg(schema), q_pg(table.name), q_pg(name),
        ", ".join(q_pg(c) for c in fk.columns), q_pg(schema),
        q_pg(fk.ref_table), ", ".join(q_pg(c) for c in fk.ref_columns),
        on_delete)


# ---------------------------------------------------------------------------
# PostgreSQL 恢复 + 校验
# ---------------------------------------------------------------------------

def _pg_trgm_schema(cur) -> str | None:
    cur.execute(
        "SELECT n.nspname FROM pg_extension e "
        "JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='pg_trgm'")
    row = cur.fetchone()
    return row[0] if row else None


def _pg_opclass(cur) -> str:
    """当前角色可用的 `gin_trgm_ops` 全名；看不到时返回空串。

    与 `core/migrations/0003_pg_trgm_index.py` 同口径：`pg_trgm` 是数据库级
    对象，可能装在别的 schema（如演练用的 `poc`），而恢复角色未必有该 schema
    的 USAGE。此时检索仍然正确（走 C collation 扫描），只是没有索引；恢复
    不该因此整个中断（此前的实现会停在建索引阶段，连校验都跑不到）。
    """
    cur.execute(
        "SELECT n.nspname, o.opcname FROM pg_opclass o "
        "JOIN pg_namespace n ON n.oid = o.opcnamespace "
        "WHERE o.opcname = 'gin_trgm_ops' "
        "AND o.opcmethod = (SELECT oid FROM pg_am WHERE amname = 'gin') "
        "AND has_schema_privilege(n.oid, 'USAGE') "
        "ORDER BY n.nspname <> 'pg_catalog' LIMIT 1")
    row = cur.fetchone()
    if not row:
        return ""
    return q_pg(row[0]) + "." + q_pg(row[1])


def _set_search_path(cur, schema: str) -> None:
    """把目标 schema 与 pg_trgm 所在 schema 一起放进 search_path。

    pg_trgm 是数据库级对象，只装一次；第二次恢复到另一个 schema 时
    `CREATE EXTENSION IF NOT EXISTS` 不会搬过去，必须显式把原 schema
    也加进来。注意：PG 的 opclass 解析不总是跟 search_path 走，
    `CREATE INDEX ... gin (col gin_trgm_ops)` 仍要显式限定 opclass schema。
    """
    ext = _pg_trgm_schema(cur)
    if ext and ext != schema:
        cur.execute("SET search_path TO %s, %s, public" % (
            q_pg(schema), q_pg(ext)))
    else:
        cur.execute("SET search_path TO %s, public" % q_pg(schema))


set_path = _set_search_path


def _pg_connect(dsn: str, schema: str):
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - 环境缺驱动时给出可执行提示
        raise SystemExit(
            "缺少 psycopg：pip install 'psycopg[binary]'（或发行版包 python-psycopg）"
        ) from exc
    conn = psycopg.connect(dsn, autocommit=False)
    with conn.cursor() as cur:
        cur.execute("SELECT 1")
        cur.execute("CREATE SCHEMA IF NOT EXISTS " + q_pg(schema))
        set_path(cur, schema)
        cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm SCHEMA %s" % q_pg(schema))
    conn.commit()
    return conn


def _pg_drop_tables(conn, schema: str, tables: list[TableMeta]) -> None:
    with conn.cursor() as cur:
        set_path(cur, schema)
        for t in reversed(tables):
            cur.execute("DROP TABLE IF EXISTS %s.%s CASCADE" % (q_pg(schema), q_pg(t.name)))
    conn.commit()


def _iter_snapshot_rows(snapshot_dir: Path, table: TableMeta):
    path = snapshot_dir / "data" / (table.name + ".jsonl.gz")
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def restore_pg(snapshot_dir: str | os.PathLike, dsn: str,
               schema: str = "public", drop: bool = False,
               batch_size: int = 500, copy_generated: bool = False) -> dict:
    """把快照灌进 PostgreSQL：建表 → 灌数 → 索引/外键 → 序列 → 校验。

    `copy_generated=True` 时把 `DocPlain`/`DocTitlePlain` 等生成列按普通 text
    列建表，并原样灌入源库的历史生成值。旧 MariaDB 的生成列由不同版本/排序规则
    逐步写入，同一正则在不同年代的结果并不完全一致（如软连字符 U+00AD），
    按 PG 表达式重算无法同时匹配所有历史行；只读灰度应优先保证数据逐字一致。
    """
    snap = Path(snapshot_dir)
    manifest = load_manifest(snap)
    tables = [TableMeta.from_dict(t) for t in manifest["tables"]]
    result = {"tables": [], "ok": True, "phases_s": {}, "nul_sanitized": 0}
    t_begin = time.time()
    conn = _pg_connect(dsn, schema)

    if drop:
        _pg_drop_tables(conn, schema, tables)

    used_names: set[str] = set()
    # 1) 建表（先不含外键/索引）
    t0 = time.time()
    with conn.cursor() as cur:
        set_path(cur, schema)
        for table in tables:
            cur.execute(create_table_sql(table, schema,
                                         copy_generated=copy_generated))
            # 表的 identity 序列名与表名同空间，单独登记避免撞名
            if any(c.auto for c in table.columns):
                used_names.add(("%s_id_seq" % table.name).lower())
    conn.commit()
    result["phases_s"]["ddl"] = round(time.time() - t0, 2)

    # 2) 灌数（默认跳过生成列；copy_generated 时连生成列一起原样灌入）
    t0 = time.time()
    for table in tables:
        stored = table.columns if copy_generated else table.stored
        cols = ", ".join(q_pg(c.name) for c in stored)
        placeholders = ", ".join(["%s"] * len(stored))
        # identity 列用 BY DEFAULT 建，允许显式写 id；`OVERRIDING SYSTEM VALUE`
        # 对 identity 合法、对普通表是语法错误，因此按表分别拼。
        if any(c.auto for c in table.columns):
            sql = "INSERT INTO %s.%s (%s) OVERRIDING SYSTEM VALUE VALUES (%s)" % (
                q_pg(schema), q_pg(table.name), cols, placeholders)
        else:
            sql = "INSERT INTO %s.%s (%s) VALUES (%s)" % (
                q_pg(schema), q_pg(table.name), cols, placeholders)
        batch = []
        with conn.cursor() as cur:
            for obj in _iter_snapshot_rows(snap, table):
                row = [_sanitize(decode(obj.get(c.name), c), c, result)
                       for c in stored]
                batch.append(row)
                if len(batch) >= batch_size:
                    cur.executemany(sql, batch)
                    batch.clear()
            if batch:
                cur.executemany(sql, batch)
        conn.commit()
    result["phases_s"]["data"] = round(time.time() - t0, 2)

    # 3) 普通索引（FULLTEXT 由 pg_trgm 替代，稍后单独建）
    t0 = time.time()
    with conn.cursor() as cur:
        set_path(cur, schema)
        for table in tables:
            for idx in table.indexes:
                if idx.kind == "FULLTEXT":
                    continue
                cur.execute(create_index_sql(idx, table, schema, used_names))
    conn.commit()
    result["phases_s"]["indexes"] = round(time.time() - t0, 2)

    # 4) 外键（数据灌完再加，避免顺序依赖）
    t0 = time.time()
    with conn.cursor() as cur:
        set_path(cur, schema)
        for table in tables:
            for fk in table.fks:
                cur.execute(create_fk_sql(fk, table, schema, used_names))
    conn.commit()
    result["phases_s"]["fks"] = round(time.time() - t0, 2)

    # 5) 序列对齐：保持「编号纯追加」的旧库语义（MAX+1 与 AUTO_INCREMENT 取大）
    t0 = time.time()
    seq_report = []
    with conn.cursor() as cur:
        set_path(cur, schema)
        for table in tables:
            auto_col = next((c for c in table.columns if c.auto), None)
            if not auto_col:
                continue
            cur.execute("SELECT pg_get_serial_sequence(%s, %s)",
                        ["%s.%s" % (schema, table.name), auto_col.name])
            seq = cur.fetchone()[0]
            if not seq:
                continue
            target = table.auto_increment
            if target is None:
                cur.execute("SELECT COALESCE(MAX(%s), 0) FROM %s.%s" % (
                    q_pg(auto_col.name), q_pg(schema), q_pg(table.name)))
                target = int(cur.fetchone()[0]) + 1
            # setval(seq, target-1, true) → nextval = target。
            # 用 false 会让 nextval 返回 target-1，正好复用旧库最后一个编号
            # （违反「编号只增不退」），空表则从 1 开始。
            if target <= 1:
                cur.execute("SELECT setval(%s, 1, false)", [seq])
            else:
                cur.execute("SELECT setval(%s, %s, true)", [seq, target - 1])
            cur.execute("SELECT pg_sequence_last_value(%s::regclass)", [seq])
            last = cur.fetchone()[0]
            seq_report.append({
                "table": table.name,
                "next": 1 if target <= 1 else int(last) + 1,
                "expected": target,
                "ok": (1 if target <= 1 else int(last) + 1) == target,
            })
    conn.commit()
    result["phases_s"]["sequences"] = round(time.time() - t0, 2)

    # 6) 检索替代：FULLTEXT → pg_trgm GIN（列映射见 trigram_plan）
    t0 = time.time()
    trigram = []
    trigram_skipped = []
    with conn.cursor() as cur:
        set_path(cur, schema)
        opclass = _pg_opclass(cur)
        if not opclass:
            result["trigram_warning"] = (
                "跳过 FULLTEXT 替代索引：当前角色看不到 gin_trgm_ops"
                "（pg_trgm 所在 schema 无 USAGE；检索仍可用，只是不走索引）")
        else:
            for table in tables:
                for plan in trigram_plan(table):
                    name = _index_name_available(plan["name"], used_names)
                    try:
                        # 单条失败回滚到保存点，不影响已建好的表/索引
                        with conn.transaction():
                            cur.execute(
                                'CREATE INDEX %s ON %s.%s USING gin (%s %s)' % (
                                    q_pg(name), q_pg(schema), q_pg(table.name),
                                    q_pg(plan["column"]), opclass))
                    except Exception as exc:  # noqa: BLE001 —— 索引只影响速度
                        trigram_skipped.append({
                            "table": table.name, "column": plan["column"],
                            "name": name, "error": str(exc)[:120]})
                        continue
                    trigram.append({"table": table.name, "column": plan["column"],
                                    "index": name})
    conn.commit()
    result["phases_s"]["trigram"] = round(time.time() - t0, 2)

    with conn.cursor() as cur:
        set_path(cur, schema)
        for table in tables:
            cur.execute("ANALYZE %s.%s" % (q_pg(schema), q_pg(table.name)))
    conn.commit()
    result["sequences_next"] = seq_report
    result["sequences_ok"] = all(item["ok"] for item in seq_report)
    result["trigram_indexes"] = trigram
    result["trigram_skipped"] = trigram_skipped

    # 7) 校验（同一套编码重算校验和）
    verify = verify_pg(snap, dsn, schema, conn=conn)
    result["verify"] = verify
    result["ok"] = verify["ok"] and result["sequences_ok"]
    result["elapsed_s"] = round(time.time() - t_begin, 1)
    conn.close()
    return result


def trigram_plan(table: TableMeta) -> list[dict]:
    """FULLTEXT 索引的 PostgreSQL 替代方案：对纯文本列建 trigram GIN。

    旧库用 `DocTitleTokens`/`DocTokens` 存 bigram 词元（MariaDB 无中文分词器
    的权宜之计）。PostgreSQL 用 pg_trgm 直接对 `DocTitlePlain`/`DocPlain`
    做子串索引，不再需要词元列；这里给出「哪个 FULLTEXT 由哪列取代」。
    """
    mapping = {
        "DocTitleTokens": "DocTitlePlain",
        "DocTokens": "DocPlain",
    }
    # 注意：DocTitlePlain/DocPlain 是生成列，`stored` 会排除它们；
    # 但 trigram 恰恰要建在生成列上，所以这里用全部列名。
    names = {c.name for c in table.columns}
    plans, seen = [], set()
    for idx in table.indexes:
        if idx.kind != "FULLTEXT":
            continue
        for col in idx.columns:
            target = mapping.get(col, col)
            if target in names and target not in seen:
                seen.add(target)
                plans.append({
                    "name": "idx_%s_trgm_%s" % (table.name, target),
                    "column": target,
                    "from": idx.name,
                })
    return plans


def _compare_generated(tables: list[TableMeta], snap: Path, schema: str,
                       conn, limit: int) -> list[dict]:
    """抽查生成列：目标库重算值 vs **快照里记录的源库值**。

    不从活库再读一次：快照本身带生成列的值（导出时一并读），用它比对才能
    保证「比对的是同一时点、同一个源库」。如果快照与当前连接不是同一个库
    （例如夹具库快照 + 默认连 gjxt），也不会得出假差异。
    """
    out = []
    for table in tables:
        gens = [c for c in table.columns if c.generated]
        if not gens or not table.pk:
            continue
        pk = table.pk[0]
        expected: dict = {}
        path = snap / "data" / (table.name + ".jsonl.gz")
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                obj = json.loads(line)
                expected[obj[pk].get("i")] = {c.name: obj.get(c.name) for c in gens}
                if limit and len(expected) >= limit:
                    break
        if not expected:
            continue
        keys = sorted(expected, key=lambda v: (v is None, v))
        mismatches = []
        with conn.cursor() as cur:
            set_path(cur, schema)
            cur.execute(
                "SELECT %s, %s FROM %s.%s WHERE %s = ANY(%%s) ORDER BY %s" % (
                    q_pg(pk), ", ".join(q_pg(c.name) for c in gens),
                    q_pg(schema), q_pg(table.name), q_pg(pk), q_pg(pk)),
                [keys])
            rows = cur.fetchall()
        for row in rows:
            key, vals = row[0], row[1:]
            for c, tval in zip(gens, vals):
                got = encode(tval)
                want = expected.get(key, {}).get(c.name)
                if got != want:
                    mismatches.append({
                        "pk": key, "column": c.name,
                        "source": repr(want), "target": repr(got),
                    })
        out.append({"table": table.name, "checked": len(rows),
                    "mismatches": mismatches[:10],
                    "mismatch_count": len(mismatches)})
    return out


def verify_pg(snapshot_dir: str | os.PathLike, dsn: str, schema: str = "public",
              sample_generated: int = 20, conn=None) -> dict:
    """按快照清单重算目标库的行数与校验和，并抽查生成列。"""
    snap = Path(snapshot_dir)
    manifest = load_manifest(snap)
    tables = [TableMeta.from_dict(t) for t in manifest["tables"]]
    own_conn = conn is None
    conn = conn or _pg_connect(dsn, schema)
    report = {"ok": True, "tables": [], "generated_sample": sample_generated}
    try:
        with conn.cursor() as cur:
            set_path(cur, schema)
        for table in tables:
            cols = ", ".join(q_pg(c.name) for c in table.columns)
            order = ", ".join(q_pg(c) for c in (table.pk or [table.columns[0].name]))
            stored_idx = [i for i, c in enumerate(table.columns) if not c.generated]
            h_stored = hashlib.sha256()
            h_full = hashlib.sha256()
            count = 0
            with conn.cursor(name="verify_%s" % re.sub(r"\W", "_", table.name)) as cur:
                cur.itersize = 1000
                cur.execute("SELECT %s FROM %s.%s ORDER BY %s" % (
                    cols, q_pg(schema), q_pg(table.name), order))
                for row in cur:
                    enc = [encode(v) for v in row]
                    h_full.update(_payload(enc))
                    h_stored.update(_payload([enc[i] for i in stored_idx]))
                    count += 1
            stored_ok = (count == table.row_count and
                         h_stored.hexdigest() == table.stored_digest)
            full_ok = h_full.hexdigest() == table.full_digest
            item = {
                "table": table.name,
                "rows": count, "expected_rows": table.row_count,
                "stored_digest_ok": stored_ok,
                "full_digest_ok": full_ok,
            }
            report["tables"].append(item)
            report["ok"] = report["ok"] and stored_ok and full_ok

        generated = _compare_generated(tables, snap, schema, conn, sample_generated)
        # 抽样 0 差异但 full_digest 失败，说明差异在今天抽样没覆盖到的行。
        # 失败时自动全表比对生成列，直接给出具体行，而不是只报一个 ✗。
        failed = {item["table"] for item in report["tables"]
                  if not item["full_digest_ok"]}
        if failed and sample_generated > 0:
            by_name = {item["table"]: item for item in generated}
            for item in _compare_generated(
                    [t for t in tables if t.name in failed], snap, schema, conn, 0):
                by_name[item["table"]] = item
            generated = [by_name[t.name] for t in tables if t.name in by_name]
            report["generated_full_scan"] = True
        report["generated"] = generated
        report["generated_ok"] = (
            all(g["mismatch_count"] == 0 for g in generated)
            and all(item["full_digest_ok"] for item in report["tables"])
        )

        # 序列：下一个编号必须等于旧库 AUTO_INCREMENT（只增不退，见 13 文档 7.7）
        seqs = []
        with conn.cursor() as cur:
            set_path(cur, schema)
            for table in tables:
                auto_col = next((c for c in table.columns if c.auto), None)
                if not auto_col or table.auto_increment is None:
                    continue
                cur.execute("SELECT pg_get_serial_sequence(%s, %s)",
                            ["%s.%s" % (schema, table.name), auto_col.name])
                seq = cur.fetchone()[0]
                if not seq:
                    continue
                cur.execute("SELECT pg_sequence_last_value(%s::regclass)", [seq])
                last = cur.fetchone()[0]
                got = 1 if table.auto_increment <= 1 else int(last) + 1
                seqs.append({"table": table.name, "next": got,
                             "expected": table.auto_increment,
                             "ok": got == table.auto_increment})
        report["sequences"] = seqs
        report["sequences_ok"] = all(s["ok"] for s in seqs)
        report["ok"] = (report["ok"] and report["generated_ok"]
                        and report["sequences_ok"])
    finally:
        if own_conn:
            conn.close()
    return report


# ---------------------------------------------------------------------------
# 结构盘点（只读）
# ---------------------------------------------------------------------------

def _model_tables() -> dict:
    from django.apps import apps
    out = {}
    for model in apps.get_models():
        if model._meta.app_label != "core":
            continue
        out[model._meta.db_table] = model
    return out


_FAMILY = {
    "int": "int", "integer": "int", "bigint": "int", "smallint": "int",
    "tinyint": "int", "mediumint": "int",
    "longtext": "text", "mediumtext": "text", "text": "text",
    "tinytext": "text", "varchar": "text", "char": "text", "enum": "text",
    "datetime": "datetime", "timestamp": "datetime", "date": "date",
    "time": "time", "decimal": "decimal", "numeric": "decimal",
    "float": "float", "double": "float", "bit": "bool",
    "blob": "blob", "mediumblob": "blob", "longblob": "blob", "json": "json",
}


def _family(db_type: str) -> str:
    head = re.split(r"[ (]", (db_type or "").strip().lower())[0]
    return _FAMILY.get(head, head)


def _compare_model(table: TableMeta, model, drift: list[dict]) -> None:
    """模型声明 vs 库内真实列：只报「会影响行为」的差异。

    历史库的类型写法（`int(11)`、`tinyint(4)`）与 Django 的 db_type
    （`integer`、`smallint`）本来就不逐字相同，逐字比对只会得到一屏噪音；
    这里按类型家族比，真正需要人看的是：缺列、多列、可空性、主键、家族。
    """
    model_cols = {f.column for f in model._meta.concrete_fields}
    db_cols = {c.name for c in table.columns}
    for missing in sorted(model_cols - db_cols):
        drift.append({"table": table.name, "kind": "模型列在库中不存在",
                      "column": missing})
    for extra in sorted(db_cols - model_cols):
        drift.append({"table": table.name, "kind": "库中列未映射到模型",
                      "column": extra})

    model_pk = [f.column for f in model._meta.concrete_fields
                if getattr(f, "primary_key", False)]
    if model_pk and table.pk and len(table.pk) > 1 and model_pk == table.pk[:1]:
        drift.append({"table": table.name,
                      "kind": "复合主键表只映射首列（只读）",
                      "column": "%s / 实际 %s" % (model_pk, table.pk)})
    elif sorted(model_pk) != sorted(table.pk):
        drift.append({"table": table.name, "kind": "主键不一致",
                      "column": "%s vs %s" % (model_pk, table.pk)})

    by_name = {c.name: c for c in table.columns}
    for f in model._meta.concrete_fields:
        col = by_name.get(f.column)
        if not col:
            continue
        declared = (f.db_type(connection) or "").upper()
        if declared and _family(declared) != _family(col.column_type):
            drift.append({"table": table.name, "kind": "类型家族不一致",
                          "column": "%s：模型 %s / 库 %s" % (
                              f.column, declared, col.column_type)})
        if not f.null and col.nullable:
            # 模型比库更严格才会出问题（读到 NULL / 写入被库拒绝）；
            # 模型更宽松（null=True 而库 NOT NULL）是只读映射的既有写法，只计数。
            drift.append({"table": table.name, "kind": "可空性不一致（模型更严格）",
                          "column": "%s：模型 null=False / 库 nullable=True" % f.column})
        elif f.null and not col.nullable:
            drift.append({"table": table.name, "kind": "可空性更宽松（仅计数）",
                          "column": f.column})


def fingerprint(tables: list[str] | None = None) -> dict:
    """业务表的**结构指纹**：逐表 `SHOW CREATE TABLE` 的 SHA-256 + 总摘要。

    用途：阶段 1 在生产库执行 `migrate` 前后各跑一次，证明「只登记迁移状态、
    未改任何业务表结构」。只读，可在生产上执行。
    """
    with connection.cursor() as cur:
        cur.execute(
            "SELECT TABLE_NAME FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA=DATABASE()"
        )
        names = [
            row[0] for row in cur.fetchall()
            if not row[0].startswith(SKIP_PREFIXES)
        ]
    if tables:
        wanted = {t.strip() for t in tables if t.strip()}
        names = [name for name in names if name in wanted]
    per_table: dict[str, str] = {}
    for name in sorted(names):
        with connection.cursor() as cur:
            cur.execute("SHOW CREATE TABLE %s" % connection.ops.quote_name(name))
            ddl = cur.fetchone()[1]
        per_table[name] = hashlib.sha256(ddl.encode("utf-8")).hexdigest()
    combined = "".join("%s:%s" % (name, per_table[name]) for name in sorted(per_table))
    return {
        "engine": connection.vendor,
        "database": connection.settings_dict.get("NAME", ""),
        "tables": per_table,
        "digest": hashlib.sha256(combined.encode("utf-8")).hexdigest(),
    }


def audit(deep: bool = False) -> dict:
    """比对模型与真实结构，并汇总换引擎的阻塞项。"""
    models_by_table = _model_tables()
    tables = [introspect_table(n) for n in list_tables()]
    report = {
        "source": {
            "engine": "mariadb",
            "version": _scalar("SELECT VERSION()"),
            "database": connection.settings_dict["NAME"],
        },
        "tables": [],
        "model_drift": [],
        "portability": {
            "generated_columns": 0, "fulltext_indexes": 0,
            "auto_increment_tables": 0, "composite_pk_tables": 0,
            "foreign_keys": 0, "bit_columns": 0, "nul_bytes": 0,
            "zero_dates": 0, "mixed_collations": {},
            "non_utf8_columns": 0,
        },
        "deep": deep,
    }

    collations: dict[str, list[str]] = {}
    generated_exprs: list[dict] = []
    for table in tables:
        model = models_by_table.get(table.name)
        item = {
            "table": table.name,
            "rows": table.row_count,
            "columns": len(table.columns),
            "pk": table.pk,
            "auto_increment": table.auto_increment,
            "indexes": len(table.indexes),
            "fulltext": [i.name for i in table.indexes if i.kind == "FULLTEXT"],
            "generated": [c.name for c in table.columns if c.generated],
            "fk": len(table.fks),
            "model": model.__name__ if model else None,
        }
        report["tables"].append(item)

        p = report["portability"]
        p["generated_columns"] += len(item["generated"])
        p["fulltext_indexes"] += len(item["fulltext"])
        if any(c.auto for c in table.columns):
            p["auto_increment_tables"] += 1
        if len(table.pk) > 1:
            p["composite_pk_tables"] += 1
        p["foreign_keys"] += len(table.fks)
        p["bit_columns"] += sum(1 for c in table.columns if c.data_type == "bit")
        for c in table.columns:
            if c.collation:
                collations.setdefault(c.collation, []).append(
                    "%s.%s" % (table.name, c.name))
            if c.charset and c.charset not in ("utf8mb4", "utf8", None):
                p["non_utf8_columns"] += 1
        for c in table.columns:
            if c.generated:
                generated_exprs.append({
                    "table": table.name, "column": c.name,
                    "mariadb": c.genexpr,
                    "postgresql": pg_generated_expr(c.genexpr or ""),
                })

        # —— 模型与真实结构的漂移 ——
        if model:
            _compare_model(table, model, report["model_drift"])
        else:
            report["model_drift"].append({
                "table": table.name, "kind": "库中有表但无模型", "column": "-"})

        # —— 数据级风险（可选深扫）——
        if deep:
            for c in table.columns:
                if c.generated:
                    # 生成列由基列派生，扫描它只会把同样的脏值再算一遍
                    continue
                if c.data_type in ("datetime", "timestamp", "date"):
                    try:
                        n = int(_scalar(
                            "SELECT COUNT(*) FROM %s WHERE CAST(%s AS CHAR) "
                            "LIKE '0000-00-00%%'" % (q_my(table.name), q_my(c.name))
                        ) or 0)
                        p["zero_dates"] += n
                    except Exception:  # noqa: BLE001
                        pass
                if c.data_type in _TEXT_TYPES:
                    try:
                        # 必须按二进制比较：utf8mb4_unicode_ci 把控制字符当作
                        # 零权重，CHAR(0) 会错误命中 \x1e/\x1f（修订差异分隔符）。
                        n = int(_scalar(
                            "SELECT COUNT(*) FROM %s WHERE INSTR(CAST(%s AS BINARY), "
                            "CHAR(0)) > 0" % (q_my(table.name), q_my(c.name))) or 0)
                        p["nul_bytes"] += n
                    except Exception:  # noqa: BLE001
                        pass

    report["portability"]["mixed_collations"] = {
        k: {"count": len(v), "sample": v[:3]} for k, v in sorted(collations.items())
    }
    report["generated_expressions"] = generated_exprs
    return report


def audit_lines(report: dict) -> list[str]:
    """把结构盘点报告渲染成行列表，供 CLI 的 stdout 统一输出。"""
    lines: list[str] = []
    src = report["source"]
    lines.append("源库：%s %s / %s" % (src["engine"], src["version"], src["database"]))
    lines.append("")
    lines.append("%-16s %7s %4s %-22s %6s %s" % (
        "表", "行数", "列", "主键", "索引", "备注"))
    for t in report["tables"]:
        notes = []
        if t["fulltext"]:
            notes.append("FULLTEXT:%d" % len(t["fulltext"]))
        if t["generated"]:
            notes.append("生成列:" + ",".join(t["generated"]))
        if len(t["pk"]) > 1:
            notes.append("复合主键")
        if not t["model"]:
            notes.append("无模型")
        lines.append("%-16s %7d %4d %-22s %6d %s" % (
            t["table"], t["rows"], t["columns"], ",".join(t["pk"]), t["indexes"],
            " ".join(notes)))
    lines.append("")
    p = report["portability"]
    lines.append("换引擎阻塞项：生成列 %d · FULLTEXT %d · AUTO_INCREMENT 表 %d · "
                 "复合主键表 %d · 外键 %d · bit 列 %d" % (
                     p["generated_columns"], p["fulltext_indexes"],
                     p["auto_increment_tables"], p["composite_pk_tables"],
                     p["foreign_keys"], p["bit_columns"]))
    lines.append("字符集：非 utf8mb4 列 %d；排序规则 %d 种" % (
        p["non_utf8_columns"], len(p["mixed_collations"])))
    for name, info in p["mixed_collations"].items():
        lines.append("  · %-26s %d 列  %s" % (
            name, info["count"], ", ".join(info["sample"])))
    if report["deep"]:
        lines.append("深扫：零日期 %d 行 · NUL 字符 %d 处" % (
            p["zero_dates"], p["nul_bytes"]))
    lines.append("")
    loose = [d for d in report["model_drift"] if d["kind"].startswith("可空性更宽松")]
    real = [d for d in report["model_drift"] if d not in loose]
    if real:
        lines.append("模型 / 真实结构漂移 %d 处：" % len(real))
        for d in real:
            lines.append("  · %-16s %s：%s" % (d["table"], d["kind"], d["column"]))
    else:
        lines.append("模型 / 真实结构：无阻塞性漂移")
    if loose:
        lines.append("另有 %d 处「模型可空、库 NOT NULL」——只读映射的既有写法，不阻塞迁移"
                     % len(loose))
    lines.append("")
    lines.append("生成列改写（MariaDB → PostgreSQL）：")
    for g in report["generated_expressions"]:
        lines.append("  · %s.%s" % (g["table"], g["column"]))
        lines.append("      MariaDB : %s" % g["mariadb"])
        lines.append("      PG      : %s" % g["postgresql"])
    return lines
