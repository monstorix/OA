"""OAuth 2.0 客户端登记：create / list / disable / enable / rotate-secret。

    python3 manage.py oauthclient create --name "字幕工具" --scope docs.read,docs.text \
        --redirect-uri http://127.0.0.1:8000/callback --confidential
    python3 manage.py oauthclient list
    python3 manage.py oauthclient disable oa-content-bridge
    python3 manage.py oauthclient enable oa-content-bridge
    python3 manage.py oauthclient rotate-secret oa-content-bridge

机密客户端密钥只在 create / rotate-secret 时显示一次，库里只存 SHA-256；公开客户端
（PKCE/设备码）不需要密钥，也不需要回调地址（设备码流程）。管理服务与网页管理页
共用 `core.oauth`，操作都会写系统日志（category=api）。
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from core.api.http import fmt_datetime
from core.models import OAuthClient, OAuthGrant, OAuthToken
from core.oauth import (
    OAuthError,
    create_client,
    rotate_client_secret,
    set_client_enabled,
)


class Command(BaseCommand):
    help = "OAuth 客户端管理（create / list / disable / enable / rotate-secret）"

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)

        create = sub.add_parser("create", help="登记新的 OAuth 客户端")
        create.add_argument("--name", required=True, help="应用显示名")
        create.add_argument("--client-id", default="", help="自定义 client_id（默认自动生成）")
        create.add_argument(
            "--scope", default="docs.read,docs.text",
            help="允许的 scope，逗号或空格分隔",
        )
        create.add_argument(
            "--redirect-uri", action="append", default=[],
            help="允许的回调地址，可重复；授权码+PKCE 必需",
        )
        create.add_argument("--public", action="store_true", help="公开客户端（默认）")
        create.add_argument("--confidential", action="store_true", help="机密客户端（需 secret）")
        create.add_argument("--json", action="store_true")

        listing = sub.add_parser("list", help="列出已登记客户端")
        listing.add_argument("--json", action="store_true")

        for action in ("disable", "enable"):
            command = sub.add_parser(action, help="%s指定 client_id" % ("停用" if action == "disable" else "启用"))
            command.add_argument("client_id")
            command.add_argument("--json", action="store_true")

        rotate = sub.add_parser("rotate-secret", help="轮换机密客户端密钥（新密钥只显示一次）")
        rotate.add_argument("client_id")
        rotate.add_argument("--json", action="store_true")

    def handle(self, *args, **opts):
        action = opts["action"]
        if action == "create":
            return self._create(opts)
        if action == "list":
            return self._list(opts)
        if action == "rotate-secret":
            return self._rotate_secret(opts)
        return self._toggle(opts, enabled=(action == "enable"))

    def _create(self, opts) -> None:
        if opts.get("confidential") and opts.get("public"):
            raise CommandError("--public 与 --confidential 只能选一个")
        is_public = not bool(opts.get("confidential"))
        try:
            secret, client = create_client(
                opts["name"], opts["scope"],
                redirect_uris=opts.get("redirect_uri") or [],
                is_public=is_public,
                client_id=opts.get("client_id") or "",
                actor_id=None,
            )
        except (ValueError, OAuthError) as exc:
            raise CommandError(getattr(exc, "description", str(exc)))
        payload = {
            "ok": True,
            "client_id": client.client_id,
            "name": client.name,
            "is_public": client.is_public,
            "allowed_scopes": client.allowed_scopes.split(",") if client.allowed_scopes else [],
            "redirect_uris": client.redirect_uris,
            "secret": secret,
        }
        if opts["json"]:
            self.stdout.write(json.dumps(payload, ensure_ascii=False))
            return
        self.stdout.write("client_id: %s" % client.client_id)
        self.stdout.write("name: %s  type: %s  scopes: %s" % (
            client.name, "公开" if client.is_public else "机密", client.allowed_scopes,
        ))
        if secret:
            self.stdout.write("secret: %s" % secret)
            self.stdout.write("请立即保存：客户端密钥只显示这一次，库里只留哈希。")
        else:
            self.stdout.write("公开客户端：使用 PKCE（授权码流程）或设备码流程，不需要密钥。")

    def _list(self, opts) -> None:
        rows = []
        for client in OAuthClient.objects.order_by("id"):
            rows.append({
                "id": client.id,
                "client_id": client.client_id,
                "name": client.name,
                "is_public": client.is_public,
                "enabled": client.enabled,
                "allowed_scopes": client.allowed_scopes.split(",") if client.allowed_scopes else [],
                "redirect_uris": client.redirect_uris,
                "grant_count": OAuthGrant.objects.filter(
                    client=client, revoked_at__isnull=True).count(),
                "active_token_count": OAuthToken.objects.filter(
                    client=client, revoked=False).count(),
                "created_at": fmt_datetime(client.created_at),
            })
        if opts["json"]:
            self.stdout.write(json.dumps({"ok": True, "items": rows}, ensure_ascii=False))
            return
        if not rows:
            self.stdout.write("暂无 OAuth 客户端。")
            return
        for item in rows:
            self.stdout.write(
                "%4d  %-24s %-16s %-4s %-6s scopes=%s redirects=%d grants=%d tokens=%d" % (
                    item["id"], item["client_id"], item["name"][:16],
                    "公开" if item["is_public"] else "机密",
                    "启用" if item["enabled"] else "停用",
                    ",".join(item["allowed_scopes"]), len(item["redirect_uris"]),
                    item["grant_count"], item["active_token_count"],
                )
            )

    def _toggle(self, opts, *, enabled: bool) -> None:
        client = OAuthClient.objects.filter(client_id=opts["client_id"]).first()
        if client is None:
            raise CommandError("客户端不存在：%s" % opts["client_id"])
        set_client_enabled(client, enabled)
        if opts["json"]:
            self.stdout.write(json.dumps({
                "ok": True, "client_id": client.client_id, "enabled": enabled,
            }, ensure_ascii=False))
        else:
            self.stdout.write("已%s客户端 %s。" % ("启用" if enabled else "停用", client.client_id))

    def _rotate_secret(self, opts) -> None:
        client = OAuthClient.objects.filter(client_id=opts["client_id"]).first()
        if client is None:
            raise CommandError("客户端不存在：%s" % opts["client_id"])
        try:
            secret, client = rotate_client_secret(client)
        except ValueError as exc:
            raise CommandError(str(exc))
        payload = {
            "ok": True,
            "client_id": client.client_id,
            "name": client.name,
            "secret": secret,
        }
        if opts["json"]:
            self.stdout.write(json.dumps(payload, ensure_ascii=False))
            return
        self.stdout.write("client_id: %s" % client.client_id)
        self.stdout.write("secret: %s" % secret)
        self.stdout.write("请立即保存：旧密钥立即失效，新密钥只显示这一次，库里只留哈希。")
