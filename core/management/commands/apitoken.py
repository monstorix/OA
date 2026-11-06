"""API 令牌管理：签发 / 列表 / 吊销。

明文只显示一次：库里只存 SHA-256 哈希，签发后无法再取回。运维流程：
    python3 manage.py apitoken create --name 字幕组 --scopes docs.read,docs.text
    python3 manage.py apitoken list
    python3 manage.py apitoken revoke 3
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from core.api import ALL_SCOPES
from core.api.auth import parse_scopes
from core.api.http import fmt_datetime
from core.api.tokens import create as create_token, list_rows, revoke as revoke_tokens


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
        try:
            raw, token = create_token(opts["name"], opts["scopes"], opts["expires"])
        except ValueError as exc:
            raise CommandError(str(exc))
        scopes = parse_scopes(token.scopes)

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
        items = [
            {
                "id": row["id"],
                "name": row["name"],
                "scopes": row["scopes"],
                "created_at": fmt_datetime(row["created_at"]),
                "last_used_at": fmt_datetime(row["last_used_at"]),
                "expires_at": fmt_datetime(row["expires_at"]),
                "revoked": row["revoked"],
            }
            for row in list_rows()
        ]
        if opts["json"]:
            self.stdout.write(json.dumps({"ok": True, "items": items}, ensure_ascii=False))
            return
        if not items:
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
        try:
            count = revoke_tokens(opts["target"])
        except ValueError as exc:
            raise CommandError(str(exc))
        if opts["json"]:
            self.stdout.write(json.dumps({"ok": True, "revoked": count}, ensure_ascii=False))
        else:
            self.stdout.write("已吊销 %d 个 token。" % count)
