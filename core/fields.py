"""项目自定义字段。

`NaiveDateTimeField` 是 HANDOVER/13 决策 2 的落点：旧站 `USE_TZ=False`，
MariaDB 用 `datetime` 存墙上时间。Django 的 PostgreSQL 后端默认把
`DateTimeField` 生成为 `timestamp with time zone`，会在会话时区变化时
改变同一行的值；显式返回 `timestamp without time zone` 才能与旧库逐值对齐。
"""

from django.db import models


class NaiveDateTimeField(models.DateTimeField):
    """无时区的墙上时间；MariaDB 行为不变，PostgreSQL 强制 without time zone。"""

    def db_type(self, connection):
        if connection.vendor == "postgresql":
            return "timestamp without time zone"
        if connection.vendor == "mysql":
            # 与旧库的 datetime 完全一致；Django 默认会生成 datetime(6)，
            # 旧库没有微秒位，保持无小数秒可避免「新建库比生产库多 3 字节」的漂移。
            return "datetime"
        return super().db_type(connection)
