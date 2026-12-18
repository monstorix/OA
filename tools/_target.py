"""验收/演练工具共用的目标环境解析（`--target local|test|prod`）。

与 `tools/pg_rehearsal.py` 共用同一套「目标 → TOML → 环境变量」约定，
避免脚本各自手工 export 时连错库：

- `local`：沿用当前环境 / 项目 `.env` 的数据库配置（默认，本地开发库）；
- `test`：`config/postgres.test.toml`（克隆/演练测试库）；
- `prod`：`config/postgres.toml`（生产库，显式指定）；
- `--config PATH` 可覆盖 test/prod，指向任意临时 TOML。

`test`/`prod` 会在启动 Django 前清掉进程里遗留的 `OA_PG_*`，并把
`OA_PG_CONFIG` 指向对应 TOML；`local` 不覆盖已有变量。
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = ("local", "test", "prod")
TARGET_CONFIGS = {
    "test": "config/postgres.test.toml",
    "prod": "config/postgres.toml",
}

# 进程内可能已带生产的 OA_PG_*（systemd EnvironmentFile / .env / 手工 export）。
# 这些键必须清掉，否则会盖过 target 指定的 TOML —— 典型事故是「以为连演练库」。
PG_ENV_KEYS = (
    "OA_PG_CONFIG", "OA_PG_DATABASE", "OA_PG_USER", "OA_PG_HOST", "OA_PG_PORT",
    "OA_PG_SCHEMA", "OA_PG_CONN_MAX_AGE", "OA_PG_TIMEOUT",
)

TEMPLATE = """[postgres]
database = "oa_rehearsal"
user = "oa"
password = "<口令>"
host = "127.0.0.1"
port = 5432
schema = "oa"
"""


def add_target_arguments(parser, *, default: str = "local") -> None:
    """给 argparse parser 加上统一的 `--target` / `--config` 参数。"""
    parser.add_argument(
        "--target", choices=TARGETS, default=default,
        help="local=当前环境（默认）；test=克隆测试库；prod=生产库",
    )
    parser.add_argument(
        "--config", default="",
        help="自定义 PostgreSQL TOML 配置（覆盖 --target）",
    )


def target_config_path(target: str, config: str = "", *, root: Path = ROOT) -> Path | None:
    """目标的 TOML 路径；`local` 且未指定 --config 时返回 None（沿用当前环境）。"""
    if config:
        path = Path(config).expanduser()
        return path if path.is_absolute() else root / path
    relative = TARGET_CONFIGS.get(target)
    if not relative:
        return None
    return root / relative


def read_pg_config(path: Path, *, target: str = "") -> dict:
    """读取 TOML 的 `[postgres]` 段；缺失/损坏给出可操作提示并退出。"""
    import tomllib

    try:
        with path.open("rb") as fh:
            return tomllib.load(fh).get("postgres", {}) or {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        hint = ""
        if target == "test" or "test" in path.name:
            hint = "\n请先创建 %s：\n%s" % (path, TEMPLATE)
        raise SystemExit("无法读取目标配置 %s：%s%s" % (path, exc, hint)) from exc


def apply_env(path: Path, conf: dict, *, reset: bool = True) -> None:
    """把目标配置写入 Django 可读的环境变量（需在 django.setup 前调用）。"""
    if not reset:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings_postgres")
        return
    for key in PG_ENV_KEYS:
        os.environ.pop(key, None)
    # 口令通常不进 TOML（由部署环境提供）；若 TOML 明确写了口令，以 TOML 为准，
    # 避免遗留的生产 OA_PG_PASSWORD 盖过演练库口令。
    if conf.get("password"):
        os.environ["OA_PG_PASSWORD"] = str(conf["password"])
    os.environ["OA_PG_CONFIG"] = str(path)
    os.environ["OA_PG_ONLY"] = "1"
    # 不能 setdefault：`.env` 里可能定义了 oa.settings（MariaDB），会抢先生效。
    os.environ["DJANGO_SETTINGS_MODULE"] = "oa.settings_postgres"


def prepare_target(target: str = "local", config: str = "", *,
                   root: Path = ROOT) -> tuple[str, Path | None, dict, bool]:
    """解析目标并写入环境变量。

    返回 `(label, path, conf, forced)`；`forced=True` 表示已按 test/prod/自定义
    配置接管连接（调用方不应再被环境里遗留的 `REGRESS_SETTINGS` 等带回默认库）。
    """
    path = target_config_path(target, config, root=root)
    if path is None:
        apply_env(path, {}, reset=False)
        return target, None, {}, False
    label = "custom" if config else target
    conf = read_pg_config(path, target=label)
    if not conf.get("database"):
        raise SystemExit("配置 %s 缺少 [postgres] database" % path)
    apply_env(path, conf, reset=True)
    return label, path, conf, True


def describe_target(label: str, path: Path | None, conf: dict) -> str:
    if path is None:
        return "%s（沿用 .env / 当前环境）" % label
    return "%s（%s → %s）" % (label, path, conf.get("database", "?"))
