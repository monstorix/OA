"""按保留期清理系统操作日志与登录限流记录（由定时任务/运维执行）。"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import LoginAttempt, SystemLog


class Command(BaseCommand):
    help = "清理超过保留期的 SystemLog 与 LoginAttempt（默认日志 180 天、限流 24 小时）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--system-days", type=int, default=180,
            help="系统操作日志保留天数（默认 180）",
        )
        parser.add_argument(
            "--login-hours", type=int, default=24,
            help="登录限流记录保留小时数（默认 24）",
        )

    def handle(self, *args, **opts):
        now = timezone.now()
        days = max(1, int(opts["system_days"] or 180))
        hours = max(1, int(opts["login_hours"] or 24))
        logs_deleted, _ = SystemLog.objects.filter(
            created_at__lt=now - timedelta(days=days)
        ).delete()
        attempts_deleted, _ = LoginAttempt.objects.filter(
            updated_at__lt=now - timedelta(hours=hours)
        ).delete()
        self.stdout.write(
            "已清理 %d 条超过 %d 天的系统日志、%d 条超过 %d 小时的登录限流记录。"
            % (logs_deleted, days, attempts_deleted, hours)
        )
