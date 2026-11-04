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

from .settings import *  # noqa: F401,F403 —— 复用站点/日志/静态等全部既有配置

_DATABASE = os.environ.get("OA_PG_DATABASE", "oa_pg")
_USER = os.environ.get("OA_PG_USER", "oa")
_PASSWORD = os.environ.get("OA_PG_PASSWORD", "")
_HOST = os.environ.get("OA_PG_HOST", "127.0.0.1")
_PORT = os.environ.get("OA_PG_PORT", "5432")
_SCHEMA = os.environ.get("OA_PG_SCHEMA", "public")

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
