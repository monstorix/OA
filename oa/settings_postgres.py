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
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

# 灰度实例最终只连 PG，不应因为 settings.py 的 MariaDB 启动校验而要求
# 再提供一份 MYSQL_*。必须在 import settings 之前设置。
os.environ.setdefault("OA_PG_ONLY", "1")

from .settings import *  # noqa: F401,F403 —— 复用站点/日志/静态等全部既有配置


def _load_pg_conf() -> dict:
    """目标库配置：`OA_PG_CONFIG` 指向 TOML；默认 `config/postgres.toml`。

    手动建库后先填这份文件（模板 `config/postgres.example.toml`），
    避免把口令写进命令历史。环境变量 `OA_PG_*` 优先于文件。
    """
    path = (os.environ.get("OA_PG_CONFIG", "").strip()
            or str(Path(BASE_DIR) / "config" / "postgres.toml"))
    try:
        with Path(path).expanduser().open("rb") as fh:
            return tomllib.load(fh).get("postgres", {})
    except (OSError, tomllib.TOMLDecodeError):
        return {}


_PG_CONF = _load_pg_conf()


def _pick(env_keys: tuple[str, ...], key: str, default: str) -> str:
    for env_key in env_keys:
        value = os.environ.get(env_key, "").strip()
        if value:
            return value
    value = _PG_CONF.get(key)
    if value not in (None, ""):
        return str(value)
    return default


_DATABASE = _pick(("OA_PG_DATABASE",), "database", "oa_pg")
_USER = _pick(("OA_PG_USER",), "user", "oa")
_PASSWORD = _pick(("OA_PG_PASSWORD",), "password", "")
_HOST = _pick(("OA_PG_HOST",), "host", "127.0.0.1")
_PORT = _pick(("OA_PG_PORT",), "port", "5432")
_SCHEMA = _pick(("OA_PG_SCHEMA",), "schema", "public")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _DATABASE,
        "USER": _USER,
        "PASSWORD": _PASSWORD,
        "HOST": _HOST,
        "PORT": _PORT,
        "OPTIONS": {"options": "-c search_path=%s,public" % _SCHEMA},
        "CONN_MAX_AGE": 0,
    }
}
