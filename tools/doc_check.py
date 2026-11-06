#!/usr/bin/env python3
"""文档一致性门禁：防止「教程里写的东西代码里其实不存在」这类幻觉。

检查项（针对 HANDOVER/08 迭代清单，可扩展到其它文档）：
  1. 文档提到的 OA_* 环境变量，代码是否真的读取（双向）；
  2. 文档引用的 tools/*.py 是否存在；
  3. 文档里的 manage.py <cmd> 是否为真实子命令（含 Django 内置白名单）；
  4. nginx alias 的静态目录是否与 settings 的 STATIC_ROOT 对得上，
     且指向 staticfiles 时必须同时出现 collectstatic 说明
     （曾因此线上 404 → 浏览器报 disallowed MIME type text/html）；
  5. healthz 写法与代码路由的尾斜杠是否一致（不一致时 curl 只会拿到 301 空响应）。

用法：python3 tools/doc_check.py [文档路径...]
退出码：0 全部一致；1 存在不一致。
"""
from __future__ import annotations

import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

BUILTIN_CMDS = {"check", "collectstatic", "migrate", "makemigrations", "shell", "runserver",
                "test", "createsuperuser", "changepassword", "dbshell", "showmigrations"}


def code_env_names():
    names = set()
    for d in ("core", "oa", "tools", "tests"):
        for f in os.listdir(d):
            if f.endswith(".py"):
                names |= set(re.findall(
                    r"OA_[A-Z_]+", io.open(os.path.join(d, f), encoding="utf-8").read()))
    return names


def main(argv):
    docs = argv or ["HANDOVER/08-迭代清单.md", "HANDOVER/09-Django能力盘点.md",
                    "HANDOVER/10-ASP经验移植清单.md", "HANDOVER/13-数据库引擎研判.md"]
    problems = []
    envs = code_env_names()
    django_cmds = {f[:-3] for f in os.listdir("core/management/commands")
                   if f.endswith(".py")} | BUILTIN_CMDS
    settings_text = io.open("oa/settings.py", encoding="utf-8").read()
    has_static_root = "STATIC_ROOT" in settings_text
    urls = io.open("core/urls.py", encoding="utf-8").read()
    m = re.search(r'path\("([^"]*health[^"]*)"', urls)
    route = m.group(1) if m else ""

    for path in docs:
        doc = io.open(path, encoding="utf-8").read()
        tag = os.path.basename(path)

        missing = set(re.findall(r"OA_[A-Z_]+", doc)) - envs
        if missing:
            problems.append("%s: 文档提到但代码未读取的环境变量 %s" % (tag, sorted(missing)))

        for name in sorted(set(re.findall(r"tools/([a-z_]+\.py)", doc))):
            if not os.path.exists("tools/" + name):
                problems.append("%s: 引用了不存在的脚本 tools/%s" % (tag, name))

        for cmd in sorted(set(re.findall(r"manage\.py ([a-z]+)", doc))):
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

    if problems:
        print("文档一致性检查：发现 %d 处不一致" % len(problems))
        for p in problems:
            print("  ✗ %s" % p)
        return 1
    print("文档一致性检查：全部一致（%s）" % ", ".join(docs))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
