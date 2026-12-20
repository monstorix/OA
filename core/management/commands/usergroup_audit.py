"""审计并回填未分组账号（默认 dry-run，`--commit` 才写库）。

取消「无身份组回退 reporter」后，零组账号将没有任何权限。
本命令先列出/统计零组账号，`--commit` 时统一补上内置 reporter 身份组
（与迁移 0032 同一口径；重复执行幂等）。
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core import rbac
from core.models import OAUser


class Command(BaseCommand):
    help = "审计未分组账号并可回填 reporter 身份组（默认 dry-run；--commit 写库）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--commit",
            action="store_true",
            help="为未分组账号补充 reporter 身份组（默认只打印统计）",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=50,
            help="明细最多显示账号数（默认 50）",
        )

    def handle(self, *args, **options):
        ungrouped = list(
            OAUser.objects.filter(groups__isnull=True).order_by("id").only(
                "id", "username", "is_active"
            )
        )
        active = [u for u in ungrouped if u.is_active]
        inactive = [u for u in ungrouped if not u.is_active]
        total = OAUser.objects.count()
        self.stdout.write(
            "账号总数 %d；已分组 %d；未分组 %d（启用 %d / 停用 %d）"
            % (total, total - len(ungrouped), len(ungrouped), len(active), len(inactive))
        )
        if ungrouped:
            limit = max(1, int(options.get("limit") or 50))
            for user in ungrouped[:limit]:
                self.stdout.write(
                    "  未分组 #%s %s（%s）"
                    % (user.id, user.username or "", "启用" if user.is_active else "停用")
                )
            if len(ungrouped) > limit:
                self.stdout.write("  …另有 %d 个未列出" % (len(ungrouped) - limit))
        if not options.get("commit"):
            if ungrouped:
                self.stdout.write("dry-run：未写库；确认后追加 --commit 回填 reporter 组")
            return
        if not ungrouped:
            self.stdout.write("没有需要回填的账号")
            return
        reporter = rbac.group_spec("reporter", force=True)
        if reporter is None:
            raise CommandError("缺少内置 reporter 身份组，无法回填")
        from django.contrib.auth.models import Group

        target = Group.objects.filter(name="reporter").first()
        if target is None:
            raise CommandError("缺少内置 reporter 身份组，无法回填")
        with transaction.atomic():
            for user in ungrouped:
                user.groups.add(target)
        rbac.bust_cache()
        self.stdout.write("已为 %d 个账号补充 reporter 身份组" % len(ungrouped))
