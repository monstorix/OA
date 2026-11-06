"""HANDOVER 文档一致性门禁：防止「文档里写的东西代码里其实不存在」。

由原 `tools/doc_check.py` 完整迁入；脚本已退役，逻辑归 pytest 统一收集。
"""

from __future__ import annotations

import io
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILTIN_CMDS = {"check", "collectstatic", "migrate", "makemigrations", "shell",
                "runserver", "test", "createsuperuser", "changepassword",
                "dbshell", "showmigrations"}
DOCS = [
    "HANDOVER/08-迭代清单.md",
    "HANDOVER/09-Django能力盘点.md",
    "HANDOVER/10-ASP经验移植清单.md",
    "HANDOVER/13-数据库引擎研判.md",
]


def _path(name: str) -> str:
    return os.path.join(ROOT, name)


def _code_env_names() -> set[str]:
    names: set[str] = set()
    for directory in ("core", "oa", "tools", "tests"):
        target = _path(directory)
        if not os.path.isdir(target):
            continue
        for name in os.listdir(target):
            if name.endswith(".py"):
                names |= set(re.findall(
                    r"OA_[A-Z_]+",
                    io.open(os.path.join(target, name), encoding="utf-8").read(),
                ))
    # 入口脚本也会读取环境变量（如 OA_SYSTEMD_UNIT），一并纳入避免误报
    manage_py = _path("manage.py")
    if os.path.exists(manage_py):
        names |= set(re.findall(
            r"OA_[A-Z_]+", io.open(manage_py, encoding="utf-8").read()
        ))
    return names


@pytest.mark.unit
def test_handover_documents_are_consistent():
    problems: list[str] = []
    envs = _code_env_names()
    django_cmds = {
        name[:-3]
        for name in os.listdir(_path("core/management/commands"))
        if name.endswith(".py")
    } | BUILTIN_CMDS
    settings_text = io.open(_path("oa/settings.py"), encoding="utf-8").read()
    has_static_root = "STATIC_ROOT" in settings_text
    urls = io.open(_path("core/urls.py"), encoding="utf-8").read()
    match = re.search(r'path\("([^"]*health[^"]*)"', urls)
    route = match.group(1) if match else ""

    for relative in DOCS:
        doc = io.open(_path(relative), encoding="utf-8").read()
        tag = os.path.basename(relative)

        missing = set(re.findall(r"OA_[A-Z_]+", doc)) - envs
        if missing:
            problems.append("%s: 文档提到但代码未读取的环境变量 %s" % (tag, sorted(missing)))

        for name in sorted(set(re.findall(r"tools/([a-z_]+\.py)", doc))):
            if not os.path.exists(_path("tools/" + name)):
                problems.append("%s: 引用了不存在的脚本 tools/%s" % (tag, name))

        for cmd in sorted(set(re.findall(r"manage\.py ([a-z_]+)", doc))):
            if cmd not in django_cmds:
                problems.append("%s: manage.py %s 不是真实子命令" % (tag, cmd))

        aliases = set(re.findall(r"alias /srv/oa/([a-z]+)/", doc))
        if "staticfiles" in aliases and not has_static_root:
            problems.append("%s: alias 指向 staticfiles，但 settings 没有 STATIC_ROOT" % tag)
        if "staticfiles" in aliases and "collectstatic" not in doc:
            problems.append("%s: alias 指向 staticfiles 却未提 collectstatic（会 404）" % tag)

        if route and not route.endswith("/") and re.search(r"/health[^\s`]*/", doc):
            problems.append("%s: 文档写成 /%s/，而路由是 /%s（尾斜杠会 301）"
                            % (tag, route, route))

    assert not problems, "文档一致性检查发现 %d 处不一致：\n%s" % (
        len(problems), "\n".join(problems))
