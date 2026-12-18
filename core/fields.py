"""项目自定义字段。

`NaiveDateTimeField` 是 HANDOVER/13 决策 2 的落点：旧站 `USE_TZ=False`，
墙上时间用无时区列保存。Django 的 PostgreSQL 后端默认把 `DateTimeField`
生成为 `timestamp with time zone`，会在会话时区变化时改变同一行的值；
显式返回 `timestamp without time zone` 才能与旧库逐值对齐。
"""

from django.db import models


class NaiveDateTimeField(models.DateTimeField):
    """无时区的墙上时间；PostgreSQL 强制 without time zone。"""

    def db_type(self, connection):
        return "timestamp without time zone"
