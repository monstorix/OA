"""读取旧站 config/site.yaml.asp 的配置子集。

旧站把 YAML 放在 ASP 注释壳里（`' ` 前缀）以防口令外泄；这里去壳后
解析两级 section.key，按文件 mtime 缓存，站点信息改动即时生效。
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from django.conf import settings

_CACHE: dict = {}


def _sections() -> dict:
    path = settings.SITE_CONFIG
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _CACHE.get("mtime") == mtime:
        return _CACHE.get("data", {})

    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return {}

    bodies: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped.startswith("'"):
            continue
        body = stripped[1:]                 # 去掉注释引号
        if body.startswith(" "):
            body = body[1:]                 # 再去掉一个分隔空格，保留相对缩进
        bodies.append(body)

    data: dict[str, dict[str, str]] = {}
    current: str | None = None
    for body in bodies:
        if not body.strip() or body.lstrip().startswith("#"):
            continue
        indent = len(body) - len(body.lstrip(" "))
        line = body.strip()
        if indent == 0 and line.endswith(":"):
            current = line[:-1].strip()
            data[current] = {}
        elif current and ":" in line:
            key, value = line.split(":", 1)
            data[current][key.strip()] = value.strip()

    _CACHE["mtime"] = mtime
    _CACHE["data"] = data
    return data


def site_name() -> str:
    return _sections().get("site", {}).get("name") or "融媒体稿件系统"


def score_total() -> int:
    try:
        return int(_sections().get("site", {}).get("score_total") or 8)
    except ValueError:
        return 8


def update_site_values(name: str, score: int) -> None:
    """行级更新站点 YAML（`settings.SITE_CONFIG`）的 site.name / site.score_total，保留其余内容。"""
    path = settings.SITE_CONFIG
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    out: list[str] = []
    section = ""
    site_header = -1
    last_site_key = -1
    seen_name = False
    seen_score = False
    for line in lines:
        match = re.match(r"^(' ?)(.*)$", line)
        if match is None:
            out.append(line)
            continue
        quote_prefix, body = match.groups()
        stripped = body.strip()
        if not stripped or stripped.startswith("#"):
            out.append(line)
            continue
        indent = len(body) - len(body.lstrip(" "))
        if indent == 0 and stripped.endswith(":"):
            section = stripped[:-1].strip()
            if section == "site":
                site_header = len(out)
            out.append(line)
            continue
        if section == "site" and ":" in stripped:
            key = stripped.split(":", 1)[0].strip()
            if key == "name":
                out.append(quote_prefix + body[:indent] + "name: " + name)
                seen_name = True
                last_site_key = len(out) - 1
                continue
            if key == "score_total":
                out.append(quote_prefix + body[:indent] + "score_total: " + str(score))
                seen_score = True
                last_site_key = len(out) - 1
                continue
            last_site_key = len(out)
        out.append(line)

    inserts = []
    if not seen_name:
        inserts.append(("  name: ", name))
    if not seen_score:
        inserts.append(("  score_total: ", str(score)))
    if inserts:
        position = last_site_key + 1 if last_site_key >= 0 else site_header + 1
        for offset, (key_text, value) in enumerate(inserts):
            out.insert(position + offset, "' " + key_text + value)

    # 备份名跟随原文件名（site.yaml → site.yaml.bak；site.yaml.asp → site.yaml.asp.bak）
    backup = path.with_name(path.name + ".bak")
    backup.write_text(raw, encoding="utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix="site_yaml_", dir=str(path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text("\n".join(out) + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    _CACHE.clear()
