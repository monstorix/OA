"""OA 新栈项目包。

PyMySQL 以纯 Python 实现 MySQL 协议，免去 mysqlclient 的编译依赖；
Django 的 mysql 后端通过它工作，连接参数与旧站共享同一份来源。

PostgreSQL 部署不需要它：未安装时直接跳过，避免只连 PG 的实例因缺 PyMySQL 起不来。
"""

try:
    import pymysql

    pymysql.install_as_MySQLdb()
except ImportError:  # pragma: no cover —— 纯 PG 部署
    pass
