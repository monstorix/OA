"""API 令牌管理：签发 / 列表 / 吊销。

明文只显示一次：库里只存 SHA-256 哈希，签发后无法再取回。运维流程：
    python3 manage.py apitoken create --name 字幕组 --scopes docs.read,docs.text
    python3 manage.py apitoken list
    python3 manage.py apitoken revoke 3
"""

from __future__ import annotations

import json
from datetime import datetime, time

from django.core.management.base import BaseCommand, CommandError

from core.api import ALL_SCOPES
from core.api.auth import create_token, hash_token, parse_scopes, scope_error
from core.api.http import fmt_datetime
from core.models import ApiToken


def _parse_expires(raw: str):
    raw = (raw or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            value = datetime.strptime(raw, fmt)
            if fmt == "%Y-%m-%d":
                value = datetime.combine(value.date(), time(23, 59, 59))
            return value
        except ValueError:
            continue
    raise CommandError("--expires 应为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS")


class Command(BaseCommand):
    help = "API token 管理（create / list / revoke）；契约见 HANDOVER/14"

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)

        create = sub.add_parser("create", help="签发新 token（明文仅显示一次）")
        create.add_argument("--name", required=True, help="用途/调用方名称")
        create.add_argument(
            "--scopes", default="docs.read",
            help="逗号分隔的 scope，可用：%s" % ",".join(ALL_SCOPES),
        )
        create.add_argument("--expires", default="", help="到期日（YYYY-MM-DD）")
        create.add_argument("--json", action="store_true")

        listing = sub.add_parser("list", help="列出全部 token（不含明文）")
        listing.add_argument("--json", action="store_true")

        revoke = sub.add_parser("revoke", help="按 id 或哈希前缀吊销")
        revoke.add_argument("target", help="token id 或哈希前缀（至少 8 位）")
        revoke.add_argument("--json", action="store_true")

    def handle(self, *args, **opts):
        action = opts["action"]
        if action == "create":
            return self._create(opts)
        if action == "list":
            return self._list(opts)
        return self._revoke(opts)

    def _create(self, opts) -> None:
        scopes = parse_scopes(opts["scopes"])
        error = scope_error(scopes)
        if error:
            raise CommandError(error)
        raw, token = create_token(opts["name"], scopes, _parse_expires(opts["expires"]))

        if opts["json"]:
            self.stdout.write(json.dumps(
                {
                    "ok": True,
                    "token": raw,
                    "id": token.id,
                    "name": token.name,
                    "scopes": scopes,
                    "expires_at": fmt_datetime(token.expires_at),
                },
                ensure_ascii=False,
            ))
            return
        self.stdout.write("token: %s" % raw)
        self.stdout.write(
            "id: %d  name: %s  scopes: %s%s" % (
                token.id, token.name, ",".join(scopes),
                "  expires: %s" % fmt_datetime(token.expires_at) if token.expires_at else "",
            )
        )
        self.stdout.write("请立即保存：明文只显示这一次，库里只留哈希。")

    def _list(self, opts) -> None:
        rows = list(ApiToken.objects.order_by("id"))
        items = [
            {
                "id": row.id,
                "name": row.name,
                "scopes": parse_scopes(row.scopes),
                "created_at": fmt_datetime(row.created_at),
                "last_used_at": fmt_datetime(row.last_used_at),
                "expires_at": fmt_datetime(row.expires_at),
                "revoked": bool(row.revoked),
            }
            for row in rows
        ]
        if opts["json"]:
            self.stdout.write(json.dumps({"ok": True, "items": items}, ensure_ascii=False))
            return
        if not rows:
            self.stdout.write("暂无 token。")
            return
        for item in items:
            self.stdout.write(
                "%4d  %-16s %-28s created=%s  used=%s  %s" % (
                    item["id"], item["name"][:16], ",".join(item["scopes"]),
                    item["created_at"], item["last_used_at"] or "-",
                    "已吊销" if item["revoked"] else "有效",
                )
            )

    def _revoke(self, opts) -> None:
        target = (opts["target"] or "").strip()
        if target.isdigit():
            qs = ApiToken.objects.filter(pk=int(target))
        elif target.startswith("oa_"):
            # 直接传明文 token 也可以：按哈希精确匹配
            qs = ApiToken.objects.filter(token_hash=hash_token(target))
        elif len(target) >= 8 and all(c in "0123456789abcdefABCDEF" for c in target):
            qs = ApiToken.objects.filter(token_hash__startswith=target.lower())
        else:
            raise CommandError("target 应为 token id、明文 token，或至少 8 位的哈希前缀")
        count = qs.update(revoked=True)
        if not count:
            raise CommandError("未找到匹配的 token：%s" % target)
        if opts["json"]:
            self.stdout.write(json.dumps({"ok": True, "revoked": count}, ensure_ascii=False))
        else:
            self.stdout.write("已吊销 %d 个 token。" % count)
