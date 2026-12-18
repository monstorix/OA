#!/usr/bin/env python3
"""应急回归入口：把 23 个历史 regress 分组调度到 pytest。

常规回归直接用 `python3 -m pytest -q`（默认套件 88 passed / 1 skipped）；
本脚本只在需要按旧组名单单跑/复核时使用，不再重复实现断言：

    python3 tools/regress.py --list        # 列出组名
    python3 tools/regress.py frontend      # 只跑某组
    python3 tools/regress.py paging
    python3 tools/regress.py all           # 全部组（等价于不带参数）
    REGRESS_UID=<管理员ID> python3 tools/regress.py storage

旧 CLI 契约保留：组名不变、无参数=全跑、`all`=全跑、`--list` 列出组；
`-v/--verbose` 仅为兼容旧命令而接受（输出仍由 pytest -q 控制）。

真实库用例的目标环境由 `--target local|test|prod` 决定（与 `tools/pg_rehearsal.py`
共用 `tools/_target.py` 配置）：
- `local`（默认）：沿用当前环境 / `.env`；settings 依次取 `REGRESS_SETTINGS`、
  `DJANGO_SETTINGS_MODULE`、`oa.settings_postgres`；
- `test`：`config/postgres.test.toml`（克隆测试库）；
- `prod`：`config/postgres.toml`（生产库，显式指定）。

`--config PATH` 可覆盖 test/prod；纯逻辑/集成组固定用 `oa.settings_test`
（与 pytest.ini 一致）。

覆盖情况：23 组均已原生化到 pytest，没有需要保留旧实现的组。
个别旧检查尚无对应用例（见 `Target.note`），此处不复制旧断言。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tools._env import load_dotenv  # noqa: E402
from tools._target import add_target_arguments, describe_target, prepare_target  # noqa: E402

load_dotenv(os.path.join(ROOT, ".env"))

REAL = "__real__"  # 运行期按 --target 解析的 settings 占位
UNIT_SETTINGS = "oa.settings_test"


@dataclass(frozen=True)
class Target:
    """一个旧分组对应的 pytest 目标。"""

    paths: tuple[str, ...]
    markers: str
    settings: str
    note: str = ""  # 非空表示该组仍有旧检查未迁入 pytest


# 组名保持原样，便于 HANDOVER/运维脚本里的旧命令继续可用。
GROUPS: dict[str, Target] = {
    "dbport": Target(("tests/test_dbport_unit.py",), "unit", UNIT_SETTINGS),
    "native": Target(
        ("tests/test_native_structure.py", "tests/test_schema_integration.py"),
        "unit or integration", UNIT_SETTINGS,
        "迁移登记/生成列读写属 integration 用例，需测试库 CREATEDB 权限",
    ),
    "logs": Target(("tests/test_logging_config.py",), "unit", UNIT_SETTINGS),
    "auth": Target(("tests/test_auth.py", "tests/test_auth_realdata.py"),
                   "unit or realdata", REAL),
    "search": Target(("tests/test_search_realdata.py", "tests/test_search_index.py"),
                     "realdata or unit", REAL,
                     "trgm 索引断言在 tests/test_schema_integration.py（integration），本组未调度"),
    "dbconf": Target(("tests/test_dbconf.py",), "unit or realdata", REAL),
    "frontend": Target(("tests/test_frontend_bs6.py",), "unit", UNIT_SETTINGS),
    "account": Target(("tests/test_account_realdata.py",), "realdata", REAL),
    "scope": Target(("tests/test_scope_realdata.py",), "realdata", REAL),
    "pages": Target(("tests/test_pages_realdata.py",), "realdata", REAL,
                    "原搜索页 hero/编辑页 DOM/匿名拦截/页脚检查尚无 pytest 用例"),
    "docs": Target(("tests/test_docs_write_realdata.py",), "realdata", REAL),
    "collab": Target(("tests/test_collab_realdata.py",), "realdata", REAL),
    "rundown": Target(("tests/test_rundown_write_realdata.py::test_export_returns_docx",),
                      "realdata", REAL),
    "rundown_write": Target(("tests/test_rundown_write_realdata.py",), "realdata", REAL),
    "misc": Target(("tests/test_misc_realdata.py", "tests/test_form_wiring.py",
                    "tests/test_tool_gates.py"), "realdata or unit", REAL),
    "common": Target(("tests/test_common.py", "tests/test_common_realdata.py"),
                     "unit or realdata", REAL),
    "rbac": Target(("tests/test_rbac_realdata.py", "tests/test_permissions_contract.py"),
                   "realdata or unit", REAL),
    "legacy": Target(("tests/test_legacy_compat.py",), "unit or realdata", REAL),
    "site": Target(
        ("tests/test_site_unit.py",
         "tests/test_site_theme_realdata.py::test_site_settings_and_login_pages",
         "tests/test_site_theme_realdata.py::test_static_assets_have_cache_fingerprint"),
        "unit or realdata", REAL,
    ),
    "theme": Target(
        ("tests/test_theme_unit.py",
         "tests/test_site_theme_realdata.py::test_theme_resolve_priority",
         "tests/test_site_theme_realdata.py::test_theme_applied_on_page"),
        "unit or realdata", REAL,
    ),
    "paging": Target(("tests/test_paging_realdata.py",), "realdata", REAL),
    "storage": Target(("tests/test_storage_unit.py", "tests/test_storage_realdata.py"),
                      "unit or realdata", REAL),
    "templates": Target(("tests/test_templates_realdata.py",), "realdata", REAL),
}

_COUNT_RE = re.compile(r"(\d+)\s+(passed|failed|skipped|error|errors|deselected)")


def _tail(text: str, lines: int = 12) -> str:
    rows = [row for row in text.strip().splitlines() if row.strip()]
    return "\n".join(rows[-lines:])


def _summary(text: str) -> str:
    """把 pytest 末尾汇总压成 passed/failed/skipped 一行。"""
    rows = [row for row in text.strip().splitlines() if row.strip()]
    last = rows[-1] if rows else ""
    counts = {kind: int(n) for n, kind in _COUNT_RE.findall(last)}
    parts = [
        "%d %s" % (counts[key], key)
        for key in ("passed", "failed", "error", "skipped", "deselected")
        if key in counts
    ]
    return ", ".join(parts) or last


def _real_settings(forced: bool) -> str:
    """真实库组的 settings：test/prod 由 target 接管，local 沿用旧优先级。"""
    if forced:
        return "oa.settings_postgres"
    return (
        os.environ.get("REGRESS_SETTINGS", "").strip()
        or os.environ.get("DJANGO_SETTINGS_MODULE", "").strip()
        or "oa.settings_postgres"
    )


def run_group(name: str, target: Target, real_settings: str) -> bool:
    """跑一个组；失败时打印尾部输出并返回 False。"""
    settings = real_settings if target.settings == REAL else target.settings
    cmd = [
        sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
        "-m", target.markers, "--ds=" + settings,
        *target.paths,
    ]
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode == 0:
        print("  ✓ %s" % _summary(output), flush=True)
        return True
    print("  ✗ %s" % _summary(output), flush=True)
    print(_tail(output), flush=True)
    return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="应急回归入口（按旧组名转调 pytest）")
    parser.add_argument("groups", nargs="*", metavar="组名", help="要跑的旧组名；省略或 all=全部")
    parser.add_argument("--list", action="store_true", help="列出组名")
    parser.add_argument("-v", "--verbose", action="store_true", help=argparse.SUPPRESS)
    add_target_arguments(parser, default="local")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    if args.list:
        print("检查组:", " ".join(GROUPS))
        return 0

    names = list(args.groups)
    if not names or "all" in names:
        names = list(GROUPS)
    unknown = [name for name in names if name not in GROUPS]
    if unknown:
        print("未知检查组:", unknown)
        return 2

    label, path, conf, forced = prepare_target(args.target, args.config)
    real_settings = _real_settings(forced)
    print("目标：%s" % describe_target(label, path, conf), flush=True)

    failed = []
    for name in names:
        target = GROUPS[name]
        print("=== %s ===" % name, flush=True)
        if target.note:
            print("  · %s" % target.note, flush=True)
        if not run_group(name, target, real_settings):
            failed.append(name)

    print()
    print("通过 %d / %d 组" % (len(names) - len(failed), len(names)))
    if failed:
        print("失败组:", " ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
