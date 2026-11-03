#!/usr/bin/env python3
"""查询本地 Bootstrap 6 样式表（避免在 381KB 单行 min.css 上用 shell 管道扫描）。

为什么要有它：`tr '}' '\\n' < bootstrap.min.css | grep ...` 这类命令会把整份
压缩 CSS 摊成一行行再匹配，输出巨大、偶尔把终端卡住；而直接用编辑器打开
min.css 也不现实。这个脚本来做「按选择器找规则」和「确认类名是否存在」两件事，
输出有界（每条规则截断、总量有上限）。

用法：
    cd <仓库根>
    python3 tools/bs6_lookup.py .check .form-field       # 按选择器子串找规则
    python3 tools/bs6_lookup.py --grep table --limit 40  # 正则找规则
    python3 tools/bs6_lookup.py --has .table-stacked .dialog

退出码：0 找到；1 没找到（便于脚本里做断言）。
"""

from __future__ import annotations

import argparse
import os
import re
import sys

CSS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "static", "vendor", "bootstrap6", "bootstrap.min.css",
)
RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
MAX_RULE_CHARS = 420


def load_rules() -> list[tuple[str, str]]:
    with open(CSS_PATH, encoding="utf-8") as fh:
        css = fh.read()
    return [(sel.strip(), body.strip()) for sel, body in RULE_RE.findall(css)]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="查询本地 Bootstrap 6 CSS")
    parser.add_argument("selectors", nargs="*", help="选择器子串（多个为“或”）")
    parser.add_argument("--grep", help="正则匹配选择器")
    parser.add_argument("--limit", type=int, default=12, help="最多输出多少条（默认 12）")
    parser.add_argument("--has", nargs="*", default=[], help="只判断这些选择器是否存在")
    parser.add_argument("--text", help="在原始 CSS 文本里找片段（查 CSS 变量定义等）")
    parser.add_argument("--full", action="store_true", help="不截断规则体")
    args = parser.parse_args(argv)

    rules = load_rules()

    if args.text:
        with open(CSS_PATH, encoding="utf-8") as fh:
            css = fh.read()
        at = css.find(args.text)
        if at < 0:
            print("没有找到：%s" % args.text)
            return 1
        start = max(0, at - 80)
        print("…%s…" % css[start:at + len(args.text) + 120].replace("\n", " "))
        return 0

    if args.has:
        missing = []
        for name in args.has:
            hit = any(name in sel for sel, _ in rules)
            print(("✓ " if hit else "✗ ") + name)
            if not hit:
                missing.append(name)
        return 0 if not missing else 1

    if args.grep:
        pattern = re.compile(args.grep)
        matched = [(s, b) for s, b in rules if pattern.search(s)]
    elif args.selectors:
        matched = [(s, b) for s, b in rules if any(k in s for k in args.selectors)]
    else:
        parser.print_help()
        return 2

    if not matched:
        print("没有匹配的规则")
        return 1

    shown = matched[: args.limit]
    for sel, body in shown:
        if not args.full and len(body) > MAX_RULE_CHARS:
            body = body[:MAX_RULE_CHARS] + " …"
        print("%s { %s }" % (sel, body))
    if len(matched) > len(shown):
        print("… 另有 %d 条匹配（用 --limit 调整）" % (len(matched) - len(shown)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
