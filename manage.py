#!/usr/bin/env python3
"""Django 管理入口 —— OA 新栈（v2）。

仓库根即 Django 项目根（`manage.py` 与 `oa/`、`core/`、`templates/` 同层）；
旧 ASP 站已归档为 tag `v1.0-final`（工作区不再保留 `v1/`），生产已切 PostgreSQL
（`oa.settings_postgres`），MariaDB 仅作冷归档（`--settings=oa.settings` 显式进入）。

环境解析顺序（后者不覆盖前者）：
1. 当前 shell 变量；
2. `OA_SYSTEMD_UNIT` 指定的 systemd 单元；未指定时自动发现**指向本项目**的单元
   （生产服务名可能是 `oa-prod` 等自定义名，不能假定叫 `oa`）；
3. 同目录运行中的 gunicorn / oa.wsgi 进程环境（兜底：单元文件不在项目目录或
   读取失败时，仍能拿到 Web 进程真实的目标库）；
4. 项目根 `.env`；
5. 缺省 `DJANGO_SETTINGS_MODULE=oa.settings_postgres`。

为什么默认 PG：生产 `.env` 里常残留 MariaDB 时代只写了一半的配置，若默认
`oa.settings`，手动执行 `manage.py` 会连向旧 MariaDB 并报错，而 gunicorn 因
systemd 注入了 `DJANGO_SETTINGS_MODULE` 却正常——两套入口看到不同的库。

`install --check` / `siteconfig_import` 会打印 `OA_ENV_SYNC_SOURCE`，用来对照
Web 进程 journal 里的「数据库目标」；实现里不要写死生产路径或服务名。
"""

import os
import shlex
import sys
from pathlib import Path

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SETTINGS = "oa.settings_postgres"

UNIT_DIRS = (
    "/etc/systemd/system",
    "/run/systemd/system",
    "/lib/systemd/system",
    "/usr/lib/systemd/system",
)
# 从 Web 进程环境兜底同步时只取这些键，避免把无关变量带进管理命令
WEB_ENV_KEYS = {
    "DJANGO_SETTINGS_MODULE",
    "OA_PG_DATABASE", "OA_PG_USER", "OA_PG_PASSWORD", "OA_PG_HOST",
    "OA_PG_PORT", "OA_PG_SCHEMA", "OA_PG_CONFIG", "OA_PG_CONN_MAX_AGE",
    "OA_PG_TIMEOUT",
    "OA_DEBUG", "OA_ALLOWED_HOSTS", "OA_HTTPS", "OA_TRUST_PROXY",
    "OA_CSRF_TRUSTED_ORIGINS", "OA_SECRET_KEY", "OA_PARALLEL",
}


def _same_path(left: str, right: str) -> bool:
    try:
        return os.path.realpath(left) == os.path.realpath(right)
    except (OSError, ValueError):
        return False


def _in_project(path: str) -> bool:
    try:
        return os.path.commonpath(
            [os.path.realpath(path), os.path.realpath(PROJECT_DIR)]
        ) == os.path.realpath(PROJECT_DIR)
    except (OSError, ValueError):
        return False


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


def _parse_unit(lines: list[str]) -> tuple[str, list[str], list[str]]:
    """解析 unit：返回 (WorkingDirectory, EnvironmentFile 列表, Environment 对)。"""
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
            env_files.extend(token.lstrip("-") for token in tokens)
        elif line.startswith("Environment="):
            try:
                env_pairs.extend(shlex.split(line.split("=", 1)[1]))
            except ValueError:
                continue
    return working_dir, env_files, env_pairs


def _candidate_units() -> list[tuple[str, list[str]]]:
    """扫描 systemd 服务目录，返回 [(单元名, 文件行)]；同名以 /etc 优先。"""
    found: dict[str, list[str]] = {}
    for directory in UNIT_DIRS:
        try:
            paths = sorted(Path(directory).glob("*.service"))
        except OSError:
            continue
        for path in paths:
            if path.stem in found:
                continue
            try:
                found[path.stem] = path.read_text(
                    encoding="utf-8", errors="ignore"
                ).splitlines()
            except OSError:
                continue
    return list(found.items())


def _unit_lines(unit: str) -> list[str]:
    """按名字取 unit 文件内容（供显式指定与测试使用）。"""
    for name, lines in _candidate_units():
        if name == unit:
            return lines
    return []


def _unit_targets_project(lines: list[str]) -> bool:
    working_dir, env_files, _ = _parse_unit(lines)
    if working_dir:
        return _same_path(working_dir, PROJECT_DIR)
    return any(_in_project(path) for path in env_files)


def _apply_pairs(pairs: list[str]) -> None:
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if sep and key and key not in os.environ:
            os.environ[key] = value


def _sync_unit_env(requested: str = "") -> str:
    """把与 Web 进程同源的 systemd 环境合入当前进程，返回来源描述。

    - `OA_SYSTEMD_UNIT` 显式指定时按名字找，但仍要求目录/环境文件属于本项目；
    - 未指定时自动发现 WorkingDirectory 或 EnvironmentFile 指向本项目的单元；
    - 多个候选时**不猜**：打印警告要求显式指定，避免写错库。
    """
    if requested:
        lines = _unit_lines(requested)
        if not lines:
            print(
                "警告：未找到 systemd 单元 %s（已扫描 %s）；"
                "请确认服务名或设置 OA_SYSTEMD_UNIT" % (requested, "、".join(UNIT_DIRS)),
                file=sys.stderr,
            )
            return ""
        if not _unit_targets_project(lines):
            # 显式名字也可能撞上同机的无关服务，仍要求目录/环境文件属于本项目
            print(
                "警告：单元 %s 的工作目录/环境文件不属于 %s，已拒绝同步；"
                "请检查 OA_SYSTEMD_UNIT" % (requested, PROJECT_DIR),
                file=sys.stderr,
            )
            return ""
        chosen = [(requested, lines)]
    else:
        units = _candidate_units()
        if not units:
            return ""
        chosen = [(name, lines) for name, lines in units if _unit_targets_project(lines)]
        if not chosen:
            return ""
        if len(chosen) > 1:
            print(
                "警告：有多个 systemd 单元指向本项目：%s；"
                "请设置 OA_SYSTEMD_UNIT 显式指定"
                % "、".join(name for name, _ in chosen),
                file=sys.stderr,
            )
            return ""

    name, lines = chosen[0]
    _working_dir, env_files, env_pairs = _parse_unit(lines)
    # systemd 语义：EnvironmentFile 先应用，Environment= 再覆盖
    for path in env_files:
        _load_dotenv(path)
    _apply_pairs(env_pairs)
    return "systemd 单元 %s" % name


def _sync_web_env() -> str:
    """兜底：从运行中的 gunicorn / oa.wsgi 进程读取环境（只读白名单键）。

    服务名或 unit 路径不可控时（例如生产叫 oa-prod、unit 文件不在项目目录），
    直接读 Web 进程真实环境最可靠；读不到就返回空，继续用 `.env`/TOML。
    """
    found: dict[str, str] | None = None
    origin = ""
    conflicts: list[str] = []

    try:
        pids = sorted((p for p in os.listdir("/proc") if p.isdigit()), key=int)
    except OSError:
        return ""

    for pid in pids:
        base = "/proc/%s" % pid
        try:
            cmdline = Path(base + "/cmdline").read_bytes().replace(b"\x00", b" ")
            if b"gunicorn" not in cmdline and b"oa.wsgi" not in cmdline:
                continue
            cwd = os.path.realpath(os.readlink(base + "/cwd"))
        except OSError:
            continue
        if not _same_path(cwd, PROJECT_DIR):
            continue
        try:
            raw = Path(base + "/environ").read_bytes()
        except OSError:
            continue

        pairs: dict[str, str] = {}
        for chunk in raw.split(b"\x00"):
            if b"=" not in chunk:
                continue
            key, _, value = chunk.partition(b"=")
            key = key.decode("utf-8", "ignore")
            if key in WEB_ENV_KEYS:
                pairs[key] = value.decode("utf-8", "ignore")
        if not pairs:
            continue
        if found is None:
            found, origin = pairs, "pid %s" % pid
        elif pairs != found:
            conflicts.append(pid)

    if conflicts:
        print(
            "警告：多个 Web 进程环境不一致（pid %s），不自动合并；"
            "请设置 OA_SYSTEMD_UNIT" % "、".join(conflicts),
            file=sys.stderr,
        )
        return ""
    if found is None:
        return ""
    for key, value in found.items():
        if key not in os.environ:
            os.environ[key] = value
    return "运行中的 Web 进程（%s）" % origin


def main():
    if os.environ.get("OA_SKIP_SYSTEMD_ENV") != "1":
        source = _sync_unit_env(os.environ.get("OA_SYSTEMD_UNIT", "").strip())
        if not source:
            source = _sync_web_env()
        if source:
            os.environ["OA_ENV_SYNC_SOURCE"] = source
    _load_dotenv()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", DEFAULT_SETTINGS)

    if (
        os.environ["DJANGO_SETTINGS_MODULE"] == "oa.settings"
        and os.environ.get("OA_DEBUG", "0") == "0"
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
