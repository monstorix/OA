#!/usr/bin/env python3
"""Django 管理入口 —— OA 新栈（v2）。

仓库根即 Django 项目根（`manage.py` 与 `oa/`、`core/`、`templates/` 同层）；
旧 ASP 站已归档在 `v1/`，生产已切 PostgreSQL（`oa.settings_postgres`），
MariaDB 仅作冷归档。
"""

import os
import sys


def _load_dotenv(path: str = "") -> None:
    """把项目根 `.env` 注入 os.environ，**不覆盖**已有变量。

    为什么需要：生产上 systemd 通过 EnvironmentFile 注入环境变量，但手动执行
    `manage.py install/...` 时 shell 并没有这些变量，于是数据库配置会
    静默回退到 `config/db.toml` 或内置默认值——曾因此在生产机上连到了测试库。

    systemd 注入的优先级更高：已存在的键一律跳过，避免与本机配置互相覆盖。
    只做 KEY=VALUE 的朴素解析（支持 `export ` 前缀与成对引号），不做变量展开。
    """
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


def main():
    _load_dotenv()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "无法导入 Django：请先安装依赖（pip install -r requirements.txt）"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
