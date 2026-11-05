"""工具脚本加载项目根 `.env`（与 manage.py 同规则：不覆盖已有变量）。

`manage.py` 会自动加载 `.env`，但 `tools/*.py` 直接 `django.setup()`，
若不加载就会与线上 gunicorn（systemd EnvironmentFile）的配置不一致——
典型表现是 `OA_LEGACY_ASP`/`OA_PARALLEL` 与生产不同，验收结果失真。
"""

from __future__ import annotations

import os


def load_dotenv(path: str) -> None:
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
