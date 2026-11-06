"""WSGI 入口（生产用 gunicorn/uwsgi 调用）。

默认 PG：生产已切 `oa.settings_postgres`，MariaDB 仅冷归档。
若 systemd 单元显式设置了 `DJANGO_SETTINGS_MODULE`，以单元为准。
"""

import logging
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings_postgres")

application = get_wsgi_application()

# 启动即把「连的是哪台库、配置来自 env 还是 TOML」写进 journal：
# 生产事故里「页面突然连到 gjxt 测试库」最难查的就是 gunicorn 的进程环境。
from django.conf import settings  # noqa: E402
from core import dbmeta  # noqa: E402

logging.getLogger("oa.startup").info(
    "数据库目标：%s；TOML=%s",
    dbmeta.describe(),
    getattr(settings, "PG_CONF_FILE", "")
    or getattr(settings, "DB_CONF_FILE", "")
    or "（未使用文件）",
)
