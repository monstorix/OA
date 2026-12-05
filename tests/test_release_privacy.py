"""发布前门禁：跟踪文件中不得残留特定机构名称。

系统后续对外发布，编辑代码/文档/测试数据时可能把真实机构名带回来。
这里用最小 denylist 做离线扫描；运行时配置（config/site.yaml、.env）与
v1/ 归档不在 git 跟踪范围内，需在打包发布时单独排除。
"""

from __future__ import annotations

import os
import re
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# denylist 用 Unicode 转义 / 字符串拼接书写：避免扫描器自身成为泄露样本。
DENY = re.compile("\u90a3\u5761|np" "tv|\u767e\u8272|\u5e7f\u897f", re.I)
SKIP_PREFIXES = ("static/vendor/",)
TEXT_EXT = {
    ".py", ".html", ".md", ".txt", ".js", ".css", ".toml", ".yaml", ".yml",
    ".json", ".sql", ".example", ".ini", ".cfg",
}

pytestmark = pytest.mark.unit


def _tracked_files() -> list[str]:
    try:
        out = subprocess.check_output(
            ["git", "ls-files"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("当前环境没有 git，跳过发布前专名扫描")
    return out.splitlines()


def test_no_institution_identifiers_in_tracked_files():
    hits: list[str] = []
    for rel in _tracked_files():
        if rel.startswith(SKIP_PREFIXES):
            continue
        ext = os.path.splitext(rel)[1].lower()
        if ext not in TEXT_EXT and rel not in (".env.example",):
            continue
        path = os.path.join(ROOT, rel)
        if not os.path.isfile(path) or os.path.getsize(path) > 2_000_000:
            continue
        with open(path, encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, 1):
                if DENY.search(line):
                    hits.append("%s:%d: %s" % (rel, lineno, line.strip()[:160]))
    assert not hits, "跟踪文件仍含机构标识：\n" + "\n".join(hits)
