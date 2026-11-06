"""测试专用 settings：继承 PG 配置，但固定独立库名，避免误连业务库。

- pytest 由 `pytest.ini` 自动加载本模块，不需要命令行 export 变量；
- 纯逻辑用例不会连接数据库；
- 标注 `integration` 的用例由 pytest-django 创建 `test_oa_test`，需要测试角色有
  CREATEDB 权限（生产角色不具备，故测试与生产权限模型分离）；
- 数据库名与生产不同，即使 `OA_PG_DATABASE` 指向业务库也不会被继承。
"""

from __future__ import annotations

import os

os.environ.setdefault("OA_PG_ONLY", "1")

from .settings_postgres import *  # noqa: F401,F403,E402

# 固定测试库名：pytest-django 会再前缀 `test_`，实际创建 test_oa_test。
DATABASES["default"]["NAME"] = os.environ.get("OA_PG_TEST_DATABASE", "oa_test")
DATABASES["default"]["CONN_MAX_AGE"] = 0
# 测试库是全新库，schema 固定 public；不继承演练用的 OA_PG_SCHEMA。
DATABASES["default"]["OPTIONS"] = {"options": "-c search_path=public"}
