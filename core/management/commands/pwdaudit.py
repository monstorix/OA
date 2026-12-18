"""口令安全审计：MD5 存量、共享口令、可猜中的弱口令。

背景：旧站口令是**无盐 MD5**（32 位十六进制），新代码用 bcrypt。历史账号只要不改密
就一直停留在 MD5，而 MD5 无盐 → 库一旦泄露等同明文；同一明文在库里是同一个哈希，
所以「多人共享同一口令」可以直接被看出来（这也是迁移前唯一的取证机会）。

**顺序很重要**：先在旧哈希上跑本审计（`--export` 出清单），再开登录惰性 rehash
（`core.auth.authenticate`）。一旦 rehash，同明文会变成不同盐的哈希，共享关系就查不到了。

用法：
    python3 manage.py pwdaudit                # 摘要
    python3 manage.py pwdaudit --export a.txt # 另存「共享口令 / 弱口令」账号清单
"""

from __future__ import annotations

import hashlib
import io
import os
import re

from django.core.management.base import BaseCommand

from core.models import OAUser

# MD5 无盐 → 可以本地算哈希比对；bcrypt 做不到（这正是要尽快清掉 MD5 的原因之一）
WEAK = (
    "123456", "1234567", "12345678", "123456789", "1234567890",
    "111111", "11111111", "000000", "00000000", "888888", "88888888",
    "password", "passw0rd", "qwerty", "qwerty123", "abc123", "abc12345",
    "admin", "admin123", "administrator", "root", "test", "test123",
    "666666", "123123", "112233", "a123456", "1qaz2wsx", "qazwsx",
    "woaini", "5201314", "iloveyou", "woaini1314", "asdfghjkl",
)

OK = "\033[32m✓\033[0m"
BAD = "\033[31m✗\033[0m"
WARN = "\033[33m!\033[0m"


def _md5_payload(stored: str) -> str:
    """取 MD5 十六进制主体（兼容 legacy_md5$ 前缀与尚未迁移的原始串）。"""
    text = (stored or "").strip()
    if text.startswith("legacy_md5$"):
        text = text[len("legacy_md5$"):]
    if len(text) == 32 and re.fullmatch(r"[0-9a-fA-F]{32}", text):
        return text.upper()
    return ""


def _is_md5(stored: str) -> bool:
    return bool(_md5_payload(stored))


def _md5(raw: str) -> str:
    return hashlib.md5(raw.encode("utf-8")).hexdigest().upper()


class Command(BaseCommand):
    help = "口令安全审计（MD5 存量 / 共享口令 / 弱口令）"

    def add_arguments(self, parser):
        parser.add_argument("--export", default="", help="把问题账号清单写到文件")

    def handle(self, *args, **opts):
        rows = [
            (uid, name or "", pwd or "")
            for uid, name, pwd in OAUser.objects.order_by("id").values_list(
                "id", "username", "password"
            )
        ]

        total = len(rows)
        md5_rows = [r for r in rows if _is_md5(r[2])]
        bcrypt_rows = [
            r for r in rows
            if r[2].startswith("bcrypt_2a$") or r[2].startswith("$2")
        ]
        pbkdf2_rows = [r for r in rows if r[2].startswith("pbkdf2_")]
        other = [
            r for r in rows
            if r not in md5_rows and r not in bcrypt_rows and r not in pbkdf2_rows
        ]

        self.stdout.write("账号总数 %d" % total)
        self.stdout.write("  %s PBKDF2：%d" % (OK, len(pbkdf2_rows)))
        self.stdout.write("  %s bcrypt：%d" % (OK, len(bcrypt_rows)))
        self.stdout.write("  %s MD5（无盐，需尽快淘汰）：%d%s" % (
            BAD if md5_rows else OK, len(md5_rows),
            "" if not md5_rows else "  占 %.0f%%" % (100.0 * len(md5_rows) / total)))
        if other:
            self.stdout.write("  %s 其他/空口令：%d" % (WARN, len(other)))

        # 共享口令：同一哈希对应多个账号
        by_hash: dict[str, list[str]] = {}
        for _, name, pwd in md5_rows:
            by_hash.setdefault(_md5_payload(pwd), []).append(name)
        shared = {h: names for h, names in by_hash.items() if len(names) > 1}
        self.stdout.write("\n%s 共享同一口令的分组：%d 组，涉及 %d 个账号" % (
            BAD if shared else OK, len(shared), sum(len(v) for v in shared.values())))
        for names in sorted(shared.values(), key=len, reverse=True)[:10]:
            self.stdout.write("   %2d 人：%s" % (len(names), "、".join(names[:8]) +
                                                ("…" if len(names) > 8 else "")))

        # 弱口令：只对 MD5 有效（无盐可直接验算）
        weak_hits = []
        if md5_rows:
            table = {_md5(w): w for w in WEAK}
            for _, name, pwd in md5_rows:
                payload = _md5_payload(pwd)
                if payload in table:
                    weak_hits.append((name, table[payload]))
        self.stdout.write("\n%s 可被直接猜中的弱口令：%d 个账号" % (
            BAD if weak_hits else OK, len(weak_hits)))
        for name, pwd in weak_hits[:10]:
            self.stdout.write("   %-12s → %s" % (name, pwd))

        if opts["export"]:
            path = opts["export"]
            buf = io.StringIO()
            buf.write("# OA 口令审计清单（%d 账号 / MD5 %d）\n" % (total, len(md5_rows)))
            buf.write("\n[共享口令]\n")
            for names in sorted(shared.values(), key=len, reverse=True):
                buf.write("  %2d 人：%s\n" % (len(names), "、".join(names)))
            buf.write("\n[弱口令]\n")
            for name, pwd in weak_hits:
                buf.write("  %-12s → %s\n" % (name, pwd))
            buf.write("\n[仍为 MD5 的账号]\n")
            for _, name, _p in md5_rows:
                buf.write("  %s\n" % name)
            with io.open(path, "w", encoding="utf-8") as fh:
                fh.write(buf.getvalue())
            # 清单含明文弱口令：只给属主读写，避免同机其他账号顺手读到
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            self.stdout.write("  清单已写入 %s（含明文，权限 600，用完请删除）" % path)

        self.stdout.write("\n建议顺序：① 导出清单并通知相关人改密 → ② 观察一周 → "
                          "③ 登录惰性 rehash 兜底升级剩余 MD5 → ④ 复查本命令确认归零")
