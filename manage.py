#!/usr/bin/env python3
"""Django 管理入口 —— OA 新栈（v2）。

仓库根即 Django 项目根（`manage.py` 与 `oa/`、`core/`、`templates/` 同层）；
旧 ASP 站已归档为 tag `v1.0-final`（工作区不再保留 `v1/`），生产已切 PostgreSQL
（`oa.settings_postgres`），MariaDB 仅作冷归档（`--settings=oa.settings` 显式进入）。

环境解析顺序（后者不覆盖前者）：
1. 当前 shell 变量；
2. gunicorn systemd 单元的 `Environment=` / `EnvironmentFile=`（与线上进程同源）；
3. 项目根 `.env`；
4. 缺省 `DJANGO_SETTINGS_MODULE=oa.settings_postgres`。

为什么默认 PG：生产 `.env` 里常残留 MariaDB 时代只写了一半的配置，若默认
`oa.settings`，手动执行 `manage.py` 会连向旧 MariaDB 并报错，而 gunicorn 因
systemd 注入了 `DJANGO_SETTINGS_MODULE` 却正常——两套入口看到不同的库。
"""

import os
import shlex
import subprocess
import sys

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SETTINGS = "oa.settings_postgres"
SYSTEMD_RUNTIME = "/run/systemd/system"


def _load_dotenv(path: str = "") -> None:
    """把 env 文件注入 os.environ，**不覆盖**已有变量。

    为什么需要：生产上 systemd 通过 EnvironmentFile 注入环境变量，但手动执行
    `manage.py install/...` 时 shell 并没有这些变量，于是数据库配置会
    静默回退到 `config/db.toml` 或内置默认值——曾因此在生产机上连到了测试库。

    systemd 注入的优先级更高：已存在的键一律跳过，避免与本机配置互相覆盖。
    只做 KEY=VALUE 的朴素解析（支持 `export ` 前缀与成对引号），不做变量展开。
    """
    path = path or os.path.join(PROJECT_DIR, ".env")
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


def _systemd_available() -> bool:
    return os.path.isdir(SYSTEMD_RUNTIME)


def _unit_lines(unit: str) -> list[str]:
    """`systemctl cat` 的正文；读不到（未装服务/无权限/非 systemd）返回空。"""
    try:
        proc = subprocess.run(
            ["systemctl", "cat", unit],
            capture_output=True, text=True, timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return proc.stdout.splitlines()


def _sync_unit_env(unit: str) -> bool:
    """把 gunicorn 单元里的 Environment/EnvironmentFile 合入当前进程。

    只读、幂等、失败静默；已存在的变量不覆盖（shell 显式指定优先）。
    为避免误读同名但无关的 `oa` 服务，要求单元的 WorkingDirectory 或
    EnvironmentFile 落在本项目目录下。
    """
    lines = _unit_lines(unit)
    if not lines:
        return False

    working_dir = ""
    env_files: list[str] = []
    env_pairs: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("WorkingDirectory="):
            working_dir = line.split("=", 1)[1].strip().strip("'\"")
        elif line.startswith("EnvironmentFile="):
            try:
                tokens = shlex.split(line.split("=", 1)[1])
            except ValueError:
                continue
            for token in tokens:
                env_files.append(token.lstrip("-"))
        elif line.startswith("Environment="):
            try:
                env_pairs.extend(shlex.split(line.split("=", 1)[1]))
            except ValueError:
                continue

    def _in_project(path: str) -> bool:
        try:
            return os.path.commonpath(
                [os.path.realpath(path), os.path.realpath(PROJECT_DIR)]
            ) == os.path.realpath(PROJECT_DIR)
        except (OSError, ValueError):
            return False

    if working_dir and os.path.realpath(working_dir) != os.path.realpath(PROJECT_DIR):
        return False
    if not working_dir and not any(_in_project(path) for path in env_files):
        return False

    # systemd 语义：EnvironmentFile 先应用，Environment= 再覆盖
    for path in env_files:
        _load_dotenv(path)
    for pair in env_pairs:
        key, sep, value = pair.partition("=")
        if sep and key and key not in os.environ:
            os.environ[key] = value
    return True


def main():
    if os.environ.get("OA_SKIP_SYSTEMD_ENV") != "1" and _systemd_available():
        _sync_unit_env(os.environ.get("OA_SYSTEMD_UNIT", "oa").strip() or "oa")
    _load_dotenv()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", DEFAULT_SETTINGS)

    if (
        os.environ["DJANGO_SETTINGS_MODULE"] == "oa.settings"
        and os.environ.get("OA_DEBUG", "1") == "0"
        and not any(a == "--settings" or a.startswith("--settings=") for a in sys.argv)
    ):
        print(
            "警告：当前使用 oa.settings（MariaDB 冷归档）。生产运行时请改用 "
            "--settings=oa.settings_postgres；仅 dbport 审计旧库时才需要 MariaDB。",
            file=sys.stderr,
        )

    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "无法导入 Django：请先安装依赖（pip install -r requirements.txt）"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
