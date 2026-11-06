"""旧库遗留列：体检 / 冻结 / 备份 / 删除 / 自愈。

背景：与 ASP 共用同一个库，`oauser.urole`（中文角色）与 `sflk`（老 IIS 重写前的在线标记）
是历史包袱。v2 的权限已经不再依赖中文角色，但删列会直接影响旧站，所以要分步来：

    python3 manage.py legacy check          # 体检：还剩哪些遗留列、账号是否都已冻结
    python3 manage.py legacy adopt          # 冻结：把每个账号“当前生效的身份组”写进 site_settings
    python3 manage.py legacy backup         # 备份：导出 oauser 的遗留列到 backups/*.sql + .json
    python3 manage.py legacy drop --yes     # 删列：需先 adopt + backup（否则拒绝）
    python3 manage.py legacy heal           # 自愈：把 v2 必需但已缺失的列补回来
    python3 manage.py legacy restore <json> # 回滚：按备份把列与值写回去

顺序建议：check → adopt → backup → drop。drop 之后 `rbac` 的 urole 回退分支自动失效，
「权限设置 →旧角色映射」菜单也会自动消失。
"""

from __future__ import annotations

import datetime as _dt
import base64
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection

from core import dbmeta, rbac
from core.models import SiteSetting

TABLE = "oauser"
DEFAULT_LEGACY = ("urole", "sflk")
# v2 运行必需的列（缺失时 heal 会补回）
REQUIRED = {
    "username": "VARCHAR(20) NULL",
    "password": "VARCHAR(225) NULL",
    "sec_q": "VARCHAR(100) NULL",
    "sec_a": "VARCHAR(225) NULL",
}


def _ok(msg: str) -> None:
    print("  ✓ %s" % msg)


def _warn(msg: str) -> None:
    print("  ! %s" % msg)


def _columns() -> list[str]:
    with connection.cursor() as cursor:
        desc = connection.introspection.get_table_description(cursor, TABLE)
    return [item.name for item in desc]


def _column_types() -> dict[str, str]:
    """列名 → 真实 SQL 类型（VARCHAR(50) 这种），用于备份建表/回滚补列。"""
    with connection.cursor() as cursor:
        if connection.vendor == "postgresql":
            # format_type 能原样给出 `character varying(20)` 这类带修饰的类型；
            # to_regclass 按 search_path 解析表名（schema 由 OA_PG_SCHEMA 决定）。
            cursor.execute(
                "SELECT a.attname, format_type(a.atttypid, a.atttypmod) "
                "FROM pg_attribute a WHERE a.attrelid = to_regclass(%s) "
                "AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum",
                [TABLE],
            )
            return {row[0]: row[1] for row in cursor.fetchall()}
        cursor.execute(
            "SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [TABLE],
        )
        return {row[0]: row[1] for row in cursor.fetchall()}


def _frozen_uids() -> set[int]:
    rows = SiteSetting.objects.filter(setting_key__startswith="rbac_user_").values_list(
        "setting_key", flat=True
    )
    return {int(key[len("rbac_user_"):]) for key in rows if key[len("rbac_user_"):].isdigit()}


def _quote(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if connection.vendor == "postgresql":
            return "'\\x%s'::bytea" % raw.hex()
        # bit(1) 这类二进制列
        return "b'%d'" % int.from_bytes(raw, "big")
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if connection.vendor == "postgresql":
        # PG 默认 standard_conforming_strings=on：反斜杠是字面量，再翻倍会写坏数据
        return "'%s'" % text.replace("'", "''")
    text = text.replace("\\", "\\\\").replace("'", "''")
    return "'%s'" % text


def _jsonable(value):
    """把 bit/Decimal 之类的驱动类型变成可 JSON 存的值。"""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"__b64__": base64.b64encode(bytes(value)).decode("ascii")}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _from_jsonable(value):
    if isinstance(value, dict) and "__b64__" in value:
        return base64.b64decode(value["__b64__"])
    return value


class Command(BaseCommand):
    help = "旧库遗留列的体检、冻结、备份、删除与自愈"

    def add_arguments(self, parser):
        parser.add_argument("action",
                            choices=["check", "adopt", "backup", "drop", "heal", "restore"])
        parser.add_argument("file", nargs="?", default="", help="restore 时的备份 json 路径")
        parser.add_argument("--columns", default=",".join(DEFAULT_LEGACY),
                            help="要处理的遗留列，逗号分隔（默认 urole,sflk）")
        parser.add_argument("--yes", action="store_true", help="drop 时必须显式确认")
        parser.add_argument("--out", default="", help="backup 输出路径（默认 backups/legacy-*.sql）")

    # ------------------------------------------------------------------ 入口
    def handle(self, *args, **opts):
        action = opts["action"]
        columns = [name.strip() for name in opts["columns"].split(",") if name.strip()]
        existing = _columns()
        targets = [name for name in columns if name in existing]
        missing = [name for name in columns if name not in existing]

        # 命令内的 print 统一走 self.stdout（便于测试捕获，也方便重定向）
        import contextlib

        with contextlib.redirect_stdout(self.stdout):
            # 先把「连的是哪个库、配置来自哪里」打出来：手动执行时若 env 没进
            # 进程，配置会静默回退到 db.toml/默认值，连错库要靠这行才能察觉。
            print("数据库：%s" % dbmeta.describe())
            if action == "check":
                self._check(existing, targets, missing)
            elif action == "adopt":
                self._adopt()
            elif action == "backup":
                self._backup(targets or columns, existing, opts["out"])
            elif action == "drop":
                self._drop(targets, opts["yes"])
            elif action == "heal":
                self._heal(existing)
            elif action == "restore":
                self._restore(opts["file"])

    # ------------------------------------------------------------------ check
    def _check(self, existing: list[str], targets: list[str], missing: list[str]) -> None:
        print("[遗留列] 当前 %s 表共 %d 列" % (TABLE, len(existing)))
        if targets:
            for name in targets:
                _warn("仍在：%s" % name)
        if missing:
            _ok("已不存在：%s" % "、".join(missing))
        if not targets:
            _ok("没有遗留列需要处理")

        total = 0
        frozen = 0
        try:
            from core.models import OAUser

            total = OAUser.objects.count()
            frozen = len(_frozen_uids())
        except Exception as exc:  # noqa: BLE001
            _warn("无法统计账号：%s" % exc)
        print("\n[账号] %d 个；已冻结身份组 %d 个" % (total, frozen))
        if total and frozen < total:
            _warn("还有 %d 个账号未冻结，建议先 `legacy adopt` 再删列" % (total - frozen))
        else:
            _ok("全部账号的身份组已落到 site_settings，可安全删列")

    # ------------------------------------------------------------------ adopt
    def _adopt(self) -> None:
        from core.models import OAUser

        rbac.bust_cache()
        users = list(OAUser.objects.all())
        for user in users:
            rbac.set_user_group(user.id, rbac.group_key_for(user))
        rbac.bust_cache()
        _ok("已冻结 %d 个账号的身份组（rbac_user_<uid>）" % len(users))

    # ------------------------------------------------------------------ backup
    def _backup(self, columns: list[str], existing: list[str], out: str) -> None:
        columns = [name for name in columns if name in existing]
        if not columns:
            _warn("没有可备份的列")
            return
        types = _column_types()
        q = connection.ops.quote_name
        cols_sql = ", ".join("%s %s NULL" % (q(name), types.get(name, "VARCHAR(50)"))
                             for name in columns)
        with connection.cursor() as cursor:
            cursor.execute("SELECT %s, %s FROM %s ORDER BY %s"
                           % (q("id"),
                              ", ".join(q(name) for name in columns),
                              q(TABLE), q("id")))
            rows = cursor.fetchall()

        usage = ("psql -d <库> -f 本文件" if connection.vendor == "postgresql"
                 else "mysql oa < 本文件")
        lines = [
            "-- OA 旧库遗留列备份（%s）" % _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "-- 用法：%s" % usage,
            "CREATE TABLE IF NOT EXISTS %s (id INT NOT NULL, %s, PRIMARY KEY (id));"
            % (q(TABLE + "_legacy_backup"), cols_sql),
        ]
        for row in rows:
            values = ", ".join(_quote(value) for value in row)
            lines.append("INSERT INTO %s VALUES (%s);" % (q(TABLE + "_legacy_backup"), values))

        text = "\n".join(lines) + "\n"
        if out:
            path = Path(out).expanduser()
        else:
            stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            path = Path(settings.BASE_DIR) / "backups" / ("legacy-%s-%s.sql" % (TABLE, stamp))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

        # 同时写一份 JSON，方便 `legacy restore` 一键回滚（不依赖 mysql 客户端）
        payload = {
            "table": TABLE,
            "taken_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "columns": {name: types.get(name, "VARCHAR(50)") for name in columns},
            "rows": [[row[0]] + [_jsonable(v) for v in row[1:]] for row in rows],
        }
        json_path = path.with_suffix(".json")
        json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        _ok("已备份 %d 行 / %d 列 → %s（+ .json）" % (len(rows), len(columns), path))

    # ------------------------------------------------------------------ drop
    def _drop(self, targets: list[str], confirmed: bool) -> None:
        if not targets:
            _ok("目标列已不存在，无需删除")
            return
        from core.models import OAUser

        total = OAUser.objects.count()
        frozen = len(_frozen_uids())
        if total and frozen < total:
            _warn("有 %d 个账号未冻结身份组；先执行 `legacy adopt`，否则删列后它们会变成记者"
                  % (total - frozen))
            return
        backup_dir = Path(settings.BASE_DIR) / "backups"
        backups = sorted(backup_dir.glob("legacy-%s-*.sql" % TABLE)) if backup_dir.exists() else []
        if not backups:
            _warn("没有找到备份文件（backups/legacy-%s-*.sql），先执行 `legacy backup`" % TABLE)
            return
        if not confirmed:
            _warn("删除列会直接影响旧 ASP 站。确认已备份且旧站已下线后，加 --yes 执行")
            print("    将执行：ALTER TABLE %s DROP COLUMN %s"
                  % (connection.ops.quote_name(TABLE),
                     ", ".join(connection.ops.quote_name(name) for name in targets)))
            return

        q = connection.ops.quote_name
        with connection.cursor() as cursor:
            for name in targets:
                cursor.execute("ALTER TABLE %s DROP COLUMN %s" % (q(TABLE), q(name)))
                _ok("已删除列 %s" % name)
        rbac.oauser_columns(force=True)
        rbac.bust_cache()
        print("  最新备份：%s" % backups[-1])

    # ------------------------------------------------------------------ heal
    def _heal(self, existing: list[str]) -> None:
        missing = [name for name in REQUIRED if name not in existing]
        if not missing:
            _ok("必需列齐全：%s" % "、".join(REQUIRED))
            return
        with connection.cursor() as cursor:
            for name in missing:
                cursor.execute("ALTER TABLE %s ADD COLUMN %s %s"
                               % (connection.ops.quote_name(TABLE),
                                  connection.ops.quote_name(name), REQUIRED[name]))
                _ok("已补回列 %s" % name)
        rbac.oauser_columns(force=True)

    # ------------------------------------------------------------------ restore
    def _restore(self, file: str) -> None:
        if not file:
            _warn("用法：legacy restore backups/legacy-oauser-xxxx.json")
            return
        path = Path(file).expanduser()
        if not path.exists():
            _warn("找不到备份文件：%s" % path)
            return
        payload = json.loads(path.read_text(encoding="utf-8"))
        columns: dict[str, str] = payload.get("columns") or {}
        rows = payload.get("rows") or []
        if not columns:
            _warn("备份里没有列定义")
            return

        existing = set(_columns())
        q = connection.ops.quote_name
        with connection.cursor() as cursor:
            for name, sql_type in columns.items():
                if name not in existing:
                    cursor.execute("ALTER TABLE %s ADD COLUMN %s %s NULL"
                                   % (q(TABLE), q(name), sql_type))
                    _ok("已补回列 %s（%s）" % (name, sql_type))
        for row in rows:
            uid = row[0]
            values = [_from_jsonable(v) for v in row[1:]]
            assignments = ", ".join("%s = %%s" % q(name) for name in columns)
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE %s SET %s WHERE %s = %%s"
                    % (q(TABLE), assignments, q("id")),
                    list(values) + [uid],
                )
        rbac.oauser_columns(force=True)
        rbac.bust_cache()
        _ok("已恢复 %d 行到 %s" % (len(rows), "、".join(columns)))
