"""把旧版 `config/site.yaml` 的站点设置一次性导入 `site_settings` 表。

站点设置已改存数据库，本命令只用于迁移旧 YAML。默认 dry-run，
`--commit` 才写库；只补缺失键，不覆盖数据库里已有的值（重复执行幂等）。

用法：
    python3 manage.py siteconfig_import --dry-run
    python3 manage.py siteconfig_import --commit
    python3 manage.py siteconfig_import --file /path/to/site.yaml --commit
"""

from __future__ import annotations

import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core import dbmeta, siteconfig
from core.models import SiteSetting


def _parse_yaml(path: Path) -> dict[str, str]:
    """读取 `site:` 段，兼容纯 YAML 与旧站 ASP 注释壳（行首 `'`）。"""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CommandError("无法读取 %s：%s" % (path, exc)) from exc

    bodies: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "<%", "%>")):
            continue
        if stripped.startswith("'"):
            body = stripped[1:]
            if body.startswith(" "):
                body = body[1:]
        else:
            body = line.rstrip()
        if body.strip():
            bodies.append(body)

    data: dict[str, dict[str, str]] = {}
    current: str | None = None
    for body in bodies:
        indent = len(body) - len(body.lstrip(" "))
        line = body.strip()
        if indent == 0 and line.endswith(":"):
            current = line[:-1].strip()
            data[current] = {}
        elif current and ":" in line:
            key, value = line.split(":", 1)
            data[current][key.strip()] = value.strip()
    return data.get("site", {})


class Command(BaseCommand):
    help = "把旧 config/site.yaml 的站点设置导入 site_settings（默认 dry-run）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            default="",
            help="旧配置文件路径；默认 config/site.yaml",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="只打印将写入的内容（默认行为；与 --commit 互斥）",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="真正写库（默认只打印将写入的内容）",
        )

    def handle(self, *args, **options):
        path = Path(options["file"]).expanduser() if options["file"] else (
            Path(settings.BASE_DIR) / "config" / "site.yaml"
        )
        if not path.exists():
            raise CommandError(
                "找不到旧配置 %s；如站点设置已在数据库中，无需执行本命令" % path
            )

        legacy = _parse_yaml(path)
        if not legacy:
            raise CommandError("%s 中没有 site: 段" % path)

        commit = bool(options["commit"])
        if commit and options["dry_run"]:
            raise CommandError("--dry-run 与 --commit 互斥")
        existing = dict(
            SiteSetting.objects.filter(
                setting_key__in=list(siteconfig.KEY_MAP.values())
            ).values_list("setting_key", "setting_value")
        )

        self.stdout.write("来源：%s" % path)
        self.stdout.write("环境：%s" % (
            os.environ.get("OA_ENV_SYNC_SOURCE")
            or "未同步（使用 .env/TOML，可能与 Web 不同库）"
        ))
        self.stdout.write("数据库：%s" % dbmeta.describe())
        self.stdout.write("模式：%s" % ("写入" if commit else "dry-run（不写库）"))
        written = skipped = missing = 0

        for short_key, db_key in siteconfig.KEY_MAP.items():
            raw_value = (legacy.get(short_key) or "").strip()
            if not raw_value:
                self.stdout.write("  跳过 %-28s YAML 未配置，采用内置默认值" % db_key)
                missing += 1
                continue
            if len(raw_value) > siteconfig.MAX_VALUE_LENGTH:
                raise CommandError(
                    "%s 的值超过 %d 字符，请先在 YAML 中缩短"
                    % (db_key, siteconfig.MAX_VALUE_LENGTH)
                )
            if db_key in existing:
                self.stdout.write("  保留 %-28s 数据库已有值 %r，不覆盖"
                                  % (db_key, existing[db_key]))
                skipped += 1
                continue
            if commit:
                SiteSetting.objects.update_or_create(
                    setting_key=db_key, defaults={"setting_value": raw_value}
                )
                self.stdout.write("  写入 %-28s %s" % (db_key, raw_value))
            else:
                self.stdout.write("  将写入 %-26s %s" % (db_key, raw_value))
            written += 1

        if commit:
            siteconfig.bust_site_cache()

        self.stdout.write(
            "结果：%s %d 个键，保留已有 %d 个，YAML 缺失 %d 个"
            % ("写入" if commit else "待写入", written, skipped, missing)
        )
        if commit:
            # 回读走与页面相同的函数（含缓存层），确认本进程写入后可读
            self.stdout.write("回读：站点名=%s，总分=%s" % (
                siteconfig.site_name(), siteconfig.score_total()))
            self.stdout.write(
                "提示：Web 进程若连到不同库/schema 仍会显示默认值，"
                "请对照 journal 中的「数据库目标」"
            )
        else:
            self.stdout.write(
                "未写库（dry-run）：如需生效，请重新执行并加 --commit"
            )
