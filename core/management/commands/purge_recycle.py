"""彻底删除回收站中超过保留期的稿件（由定时任务/运维执行）。"""

from django.core.management.base import BaseCommand

from core.doclist import recycle_purge_expired


class Command(BaseCommand):
    help = "彻底删除软删超过 N 天的稿件（默认 30 天）"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30, help="保留天数（默认 30）")

    def handle(self, *args, **opts):
        days = max(1, int(opts["days"] or 30))
        count = recycle_purge_expired(days=days)
        self.stdout.write("已彻底删除 %d 篇超过 %d 天的回收站稿件。" % (count, days))
