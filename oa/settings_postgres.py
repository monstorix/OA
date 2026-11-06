"""PostgreSQL 目标库配置（迁移演练 / 灰度只读）。

用途：把 `dbport restore` 灌进 PostgreSQL 之后，用 Django 本体再做一次
「模型能不能读、页面能不能渲染」的冒烟验证；也是将来正式切库的配置雏形。

    OA_PG_DATABASE=oa_pg OA_PG_USER=oa OA_PG_PASSWORD=… \
    OA_PG_SCHEMA=oa PYTHONPATH=/path/to/psycopg \
    python3 manage.py check --settings=oa.settings_postgres

注意：
- 不设 `OA_PG_*` 时回落到本机默认（与 13 文档的演练命令一致），口令必须由
  环境或 `~/.pgpass` 提供，**不进仓库**。
- `OA_PG_SCHEMA` 放进 `search_path`，演练时指向一次性 schema，避免污染 public。
- 时间口径保持 `USE_TZ=False`（与旧站一致），因此 PG 列用 timestamp without time zone。
- 连接默认复用 60s（`OA_PG_CONN_MAX_AGE`，0=不复用）并开启健康检查：远程库上
  每请求重连的开销在翻页/检索这类多查询页面很明显。
- `OA_PG_TIMEOUT`（毫秒）可给 Web 实例设语句超时；默认不设，避免误伤建索引等 DDL。
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

# 灰度实例最终只连 PG，不应因为 settings.py 的 MariaDB 启动校验而要求
# 再提供一份 MYSQL_*。必须在 import settings 之前设置。
os.environ.setdefault("OA_PG_ONLY", "1")

from .settings import *  # noqa: F401,F403 —— 复用站点/日志/静态等全部既有配置


def _load_pg_conf() -> tuple[dict, str]:
    """目标库配置：`OA_PG_CONFIG` 指向 TOML；默认 `config/postgres.toml`。

    相对路径按 BASE_DIR 解析，不依赖 gunicorn 的 WorkingDirectory；显式指定的
    文件读不到时直接报错，不能静默回退到内置 `oa_pg/oa`（否则会连错库）。
    """
    explicit = os.environ.get("OA_PG_CONFIG", "").strip()
    path = Path(explicit).expanduser() if explicit else (
        Path(BASE_DIR) / "config" / "postgres.toml"
    )
    if not path.is_absolute():
        path = Path(BASE_DIR) / path
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh).get("postgres", {}), str(path)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        if explicit:
            raise ImproperlyConfigured(
                "OA_PG_CONFIG 无法读取：%s（%s）" % (path, exc)
            ) from exc
        return {}, ""


_PG_CONF, PG_CONF_FILE = _load_pg_conf()


def _pick(env_keys: tuple[str, ...], key: str, default: str) -> tuple[str, str]:
    for env_key in env_keys:
        value = os.environ.get(env_key, "").strip()
        if value:
            return value, "env"
    value = _PG_CONF.get(key)
    if value not in (None, ""):
        return str(value), "toml"
    return default, "default"


_DATABASE, _SRC_DATABASE = _pick(("OA_PG_DATABASE",), "database", "oa_pg")
_USER, _SRC_USER = _pick(("OA_PG_USER",), "user", "oa")
_PASSWORD, _SRC_PASSWORD = _pick(("OA_PG_PASSWORD",), "password", "")
_HOST, _SRC_HOST = _pick(("OA_PG_HOST",), "host", "127.0.0.1")
_PORT, _SRC_PORT = _pick(("OA_PG_PORT",), "port", "5432")
_SCHEMA, _SRC_SCHEMA = _pick(("OA_PG_SCHEMA",), "schema", "public")
# 连接复用：远程库上每次请求都重连（TCP + 认证）很贵，默认保持 60s；
# 设成 0 可退回「每请求新连接」的旧行为。
_CONN_MAX_AGE, _SRC_CONN_MAX_AGE = _pick(
    ("OA_PG_CONN_MAX_AGE",), "conn_max_age", "60"
)
# 语句超时（毫秒，0=不设）。默认不设置：DDL（建索引/迁移）与批量维护命令
# 可能合法地跑很久，超时该由部署方按需开启（如 Web 实例 OA_PG_TIMEOUT=60000）。
_TIMEOUT_MS, _SRC_TIMEOUT = _pick(("OA_PG_TIMEOUT",), "statement_timeout", "0")


def _as_int(value: str, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


_OPTIONS = "-c search_path=%s,public" % _SCHEMA
if _as_int(_TIMEOUT_MS, 0) > 0:
    _OPTIONS += " -c statement_timeout=%d" % _as_int(_TIMEOUT_MS, 0)

# 供 oa.wsgi / dbmeta 打印真实来源；不能沿用 MariaDB 的 DB_CONF_SOURCES。
PG_CONF_SOURCES = {
    "name": _SRC_DATABASE,
    "user": _SRC_USER,
    "password": _SRC_PASSWORD,
    "host": _SRC_HOST,
    "port": _SRC_PORT,
    "schema": _SRC_SCHEMA,
}

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _DATABASE,
        "USER": _USER,
        "PASSWORD": _PASSWORD,
        "HOST": _HOST,
        "PORT": _PORT,
        "OPTIONS": {"options": _OPTIONS},
        "CONN_MAX_AGE": _as_int(_CONN_MAX_AGE, 60),
        "CONN_HEALTH_CHECKS": True,
    }
}
