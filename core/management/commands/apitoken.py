"""API 令牌管理：签发 / 编辑 / 轮换 / 列表 / 吊销。

明文只显示一次：库里只存 SHA-256 哈希，签发后无法再取回。运维流程：
    python3 manage.py apitoken create --name 字幕制作 --scopes docs.read,docs.text
    python3 manage.py apitoken update 3 --name 字幕制作 --scopes docs.read --data-scope '{...}'
    python3 manage.py apitoken rotate 3
    python3 manage.py apitoken list
    python3 manage.py apitoken revoke 3

个人访问令牌（PAT）由登录用户在网页「我的资料 → 个人访问令牌」自助签发与轮换；
CLI 的 create/update 仅签发服务令牌，list/revoke 可一并查看与吊销 PAT。
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from core.api import ALL_SCOPES
from core.api.auth import parse_scopes
from core.api.http import fmt_datetime
from core.api.tokens import (
    create as create_token,
    list_rows,
    revoke as revoke_tokens,
    rotate as rotate_token,
    update as update_token,
)


class Command(BaseCommand):
    help = "API token 管理（create / update / rotate / list / revoke）；契约见 HANDOVER/14"

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)

        create = sub.add_parser("create", help="签发新 token（明文仅显示一次）")
        create.add_argument("--name", required=True, help="用途/调用方名称")
        create.add_argument(
            "--scopes", default="docs.read",
            help="逗号分隔的 scope，可用：%s" % ",".join(ALL_SCOPES),
        )
        create.add_argument("--expires", default="", help="到期日（YYYY-MM-DD）")
        create.add_argument(
            "--data-scope", default="",
            help='可见范围 JSON；空值表示全部，例如 {"docs":{"mode":"restricted","reporter_ids":[12]}}',
        )
        create.add_argument("--json", action="store_true")

        listing = sub.add_parser("list", help="列出全部 token（不含明文）")
        listing.add_argument("--json", action="store_true")

        revoke = sub.add_parser("revoke", help="按 id 或哈希前缀吊销")
        revoke.add_argument("target", help="token id 或哈希前缀（至少 8 位）")
        revoke.add_argument("--json", action="store_true")

        update = sub.add_parser("update", help="编辑 token 的名称/权限/到期/可见范围")
        update.add_argument("token_id", type=int, help="token id")
        update.add_argument("--name", required=True)
        update.add_argument("--scopes", default="docs.read")
        update.add_argument("--expires", default="")
        update.add_argument("--data-scope", default="")
        update.add_argument("--json", action="store_true")

        rotate = sub.add_parser("rotate", help="轮换明文（保持权限与可见范围）")
        rotate.add_argument("token_id", type=int)
        rotate.add_argument("--json", action="store_true")

    def handle(self, *args, **opts):
        action = opts["action"]
        if action == "create":
            return self._create(opts)
        if action == "list":
            return self._list(opts)
        if action == "update":
            return self._update(opts)
        if action == "rotate":
            return self._rotate(opts)
        return self._revoke(opts)

    def _create(self, opts) -> None:
        try:
            raw, token = create_token(
                opts["name"], opts["scopes"], opts["expires"],
                data_scope=opts.get("data_scope") or None,
                actor_id=None, actor_name="cli",
            )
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
                    "data_scope": token.data_scope,
                    "expires_at": fmt_datetime(token.expires_at),
                },
                ensure_ascii=False,
            ))
            return
        self.stdout.write("token: %s" % raw)
        self.stdout.write(
            "id: %d  name: %s  scopes: %s  data_scope: %s%s" % (
                token.id, token.name, ",".join(scopes), token.data_scope,
                "  expires: %s" % fmt_datetime(token.expires_at) if token.expires_at else "",
            )
        )
        self.stdout.write("请立即保存：明文只显示这一次，库里只留哈希。")

    def _update(self, opts) -> None:
        try:
            token = update_token(
                opts["token_id"], opts["name"], opts["scopes"], opts["expires"],
                data_scope=opts.get("data_scope") or None,
                actor_id=None, actor_name="cli",
            )
        except ValueError as exc:
            raise CommandError(str(exc))
        if opts["json"]:
            self.stdout.write(json.dumps({
                "ok": True,
                "id": token.id,
                "name": token.name,
                "scopes": parse_scopes(token.scopes),
                "data_scope": token.data_scope,
            }, ensure_ascii=False))
        else:
            self.stdout.write("已更新 token #%d %s" % (token.id, token.name))

    def _rotate(self, opts) -> None:
        try:
            raw, token = rotate_token(opts["token_id"], None, "cli")
        except ValueError as exc:
            raise CommandError(str(exc))
        if opts["json"]:
            self.stdout.write(json.dumps({
                "ok": True, "token": raw, "id": token.id, "name": token.name,
            }, ensure_ascii=False))
        else:
            self.stdout.write("新 token: %s" % raw)
            self.stdout.write("id: %d  name: %s；旧明文已失效。" % (token.id, token.name))

    def _list(self, opts) -> None:
        items = [
            {
                "id": row["id"],
                "name": row["name"],
                "kind": row["kind"],
                "kind_label": row["kind_label"],
                "user_id": row["user_id"],
                "username": row["username"],
                "scopes": row["scopes"],
                "data_scope_summary": row["data_scope_summary"],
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
            owner = "个人:%s" % item["username"] if item["kind"] == "pat" else "服务"
            self.stdout.write(
                "%4d  %-8s %-16s %-28s %s  created=%s  used=%s  %s" % (
                    item["id"], owner[:8], item["name"][:16], ",".join(item["scopes"]),
                    item["data_scope_summary"],
                    item["created_at"], item["last_used_at"] or "-",
                    "已吊销" if item["revoked"] else "有效",
                )
            )

    def _revoke(self, opts) -> None:
        try:
            count = revoke_tokens(opts["target"], None, "cli")
        except ValueError as exc:
            raise CommandError(str(exc))
        if opts["json"]:
            self.stdout.write(json.dumps({"ok": True, "revoked": count}, ensure_ascii=False))
        else:
            self.stdout.write("已吊销 %d 个 token。" % count)
