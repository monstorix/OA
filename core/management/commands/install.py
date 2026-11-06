"""安装向导（命令行）：环境自检 → 建表/补结构 → 初始化管理员 → 下一步提示。

设计取向（与旧站 `install.asp` 的区别）：
- 旧站把安装做进 Web 前端（897 行页面），部署期就要对着浏览器点，且页面上要处理
  「已安装判定/锁文件/模板校验」等一大堆状态，维护成本高；
- 这里改为 `manage.py` 子命令：**纯命令行、可脚本化、失败即非零退出**；
  HANDOVER/13 阶段 1 起，结构由 `migrations`（core.0001_initial）负责，
  安装流程只负责调用 `migrate` + 索引体检 + 检索回填。

用法：
    python3 manage.py install --check          # 只自检，不写库
    python3 manage.py install                 # 交互式：自检 → 补结构 → 建管理员
    python3 manage.py install --yes --admin-user admin --admin-pass '******'
"""

from __future__ import annotations

import os
import sys

import django
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection

from core import dbmeta, siteconfig

OK = "\033[32m✓\033[0m"
BAD = "\033[31m✗\033[0m"
WARN = "\033[33m!\033[0m"


def say(mark: str, label: str, detail: str = "") -> None:
    print("  %s %-34s %s" % (mark, label, detail))


class Command(BaseCommand):
    help = "安装向导：环境自检、建表与结构补齐、初始化管理员（命令行版）"

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="只做环境自检，不写数据库")
        parser.add_argument("--yes", action="store_true", help="不询问，直接执行")
        parser.add_argument("--admin-user", default="", help="管理员用户名（非交互）")
        parser.add_argument("--admin-pass", default="", help="管理员口令（非交互；建议用环境变量传入）")

    # ------------------------------------------------------------------ 自检
    def _check_env(self) -> list[str]:
        problems: list[str] = []
        print("\n[1/3] 环境自检")

        py = "%d.%d.%d" % sys.version_info[:3]
        ok = sys.version_info >= (3, 10)
        say(OK if ok else BAD, "Python 版本", py + ("" if ok else "（需 ≥ 3.10）"))
        if not ok:
            problems.append("Python 版本过低")

        say(OK, "Django 版本", django.get_version())

        db = connection.settings_dict
        pg = connection.vendor == "postgresql"
        say(OK, "数据库配置", dbmeta.describe())
        conf_file = getattr(settings, "PG_CONF_FILE", "") if pg else getattr(
            settings, "DB_CONF_FILE", "")
        say(OK, "数据库配置文件", conf_file or "（未使用 TOML，来源 env/default）")
        if dbmeta.is_default("password") and not db.get("PASSWORD"):
            say(WARN, "数据库口令", "未通过环境变量（%s）或 TOML 提供"
                % ("OA_PG_PASSWORD" if pg else "MYSQL_PASSWORD"))
            problems.append("数据库口令未配置")
        if pg:
            env_keys = ("OA_PG_HOST", "OA_PG_PORT", "OA_PG_DATABASE", "OA_PG_USER",
                        "OA_PG_PASSWORD", "OA_PG_CONFIG", "OA_PG_SCHEMA")
        else:
            env_keys = ("MYSQL_HOST", "MYSQL_PORT", "MYSQL_DATABASE", "MYSQL_USER",
                        "MYSQL_PASSWORD", "MYSQL_PASS", "OA_DB_CONFIG")
        if all(not os.environ.get(k) for k in env_keys) and (settings.BASE_DIR / ".env").exists():
            say(WARN, "数据库配置来源", "进程内没有 %s 变量；项目根存在 .env，"
                "但其中不含这些键（manage.py 已自动加载 .env，systemd 注入优先）"
                % ("OA_PG_*" if pg else "MYSQL_*"))
        elif all(not os.environ.get(k) for k in env_keys) and dbmeta.is_default("host"):
            say(WARN, "数据库配置来源", "环境变量与 TOML 均未配置，正在使用内置默认值")
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT VERSION()")
                version = cur.fetchone()[0]
            say(OK, "数据库连通", version)
        except Exception as exc:  # noqa: BLE001
            say(BAD, "数据库连通", str(exc)[:90])
            problems.append("数据库不可连接")
            return problems

        try:
            from django.db.migrations.recorder import MigrationRecorder

            applied = MigrationRecorder(connection).applied_migrations()
            if ("core", "0001_initial") in applied:
                say(OK, "数据库迁移", "core.0001_initial 已应用")
            else:
                say(WARN, "数据库迁移", "未应用：python3 manage.py migrate")
        except Exception as exc:  # noqa: BLE001
            say(WARN, "数据库迁移", "无法读取迁移记录：%s" % str(exc)[:60])

        cfg_path = settings.SITE_CONFIG
        if cfg_path.exists():
            if cfg_path.name == "site.yaml.asp":
                say(OK, "站点配置", "%s（站点名：%s，总分：%s）" % (
                    cfg_path.name, siteconfig.site_name(), siteconfig.score_total()))
                say(WARN, "站点配置来源", "仍在读旧站命名的 site.yaml.asp——"
                    "建议复制为 config/site.yaml，独立部署后不再依赖旧站文件")
            else:
                say(OK, "站点配置", "%s（站点名：%s，总分：%s）" % (
                    cfg_path.name, siteconfig.site_name(), siteconfig.score_total()))
        else:
            try:
                shown = cfg_path.relative_to(settings.BASE_DIR)
            except ValueError:      # OA_SITE_CONFIG 可指向项目外，直接显示绝对路径
                shown = cfg_path
            say(WARN, "站点配置", "尚无 %s，当前使用默认站点名（%s）；"
                "首次在「站点设置」页保存后会自动生成" % (shown, siteconfig.site_name()))

        # 检索索引：MariaDB 是 bigram FULLTEXT，未就绪时检索降级为 LIKE（不 500，但慢）；
        # PostgreSQL 直接用生成列 + C collation，可选 trgm 表达式索引，两种口径都查一下。
        try:
            if pg:
                with connection.cursor() as cur:
                    cur.execute(
                        "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
                        "AND indexname IN ('idx_doc_plain_trgm','idx_doc_title_trgm')")
                    have = {row[0] for row in cur.fetchall()}
                say(OK if have else WARN, "检索索引", "trgm 表达式索引 %d/2 个已就绪%s" % (
                    len(have), "" if have else "（检索仍可用，只是不走索引）"))
            else:
                from core import search_index

                if search_index.available():
                    say(OK, "检索索引", "已就绪")
                else:
                    say(WARN, "检索索引", "未就绪：检索将降级为 LIKE；"
                        "执行 manage.py searchsync --init 后回填（安装流程会自动做）")
        except Exception as exc:  # noqa: BLE001
            say(WARN, "检索索引", str(exc)[:70])

        # 数据库索引：缺失会让列表/计分在 2 万行时退化到全表扫描（曾致单页 86s）
        try:
            from django.core.management import call_command as _cc

            _cc("dbindex", check=True)
        except SystemExit:
            problems.append("数据库索引缺失：python3 manage.py dbindex --apply")
        except Exception as exc:  # noqa: BLE001
            say(WARN, "数据库索引", str(exc)[:70])

        static_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))))), "static")
        must = ["app.css", "vendor/bootstrap6/bootstrap.min.css", "vendor/wangeditor/index.js"]
        missing = [m for m in must if not os.path.exists(os.path.join(static_dir, m))]
        say(OK if not missing else BAD, "静态资源", "齐全" if not missing else "缺少 " + "、".join(missing))
        if missing:
            problems.append("静态资源缺失")

        if not os.environ.get("OA_SECRET_KEY") and "dev" not in str(
                connection.settings_dict.get("HOST") or ""):
            say(WARN, "OA_SECRET_KEY", "未通过环境变量设置（生产建议显式设置）")
        return problems

    # ------------------------------------------------------------------ 建表
    def _ensure_tables(self) -> list[str]:
        """结构由 migrations 负责：已有库只登记状态，空库按冻结 DDL 建表。"""
        from django.core.management import call_command

        print("\n[2/3] 数据库结构（migrations）")
        try:
            call_command("migrate", interactive=False, verbosity=1)
        except Exception as exc:  # noqa: BLE001
            say(BAD, "迁移失败", str(exc)[:120])
            return [str(exc)]
        say(OK, "结构就绪", "core.0001_initial（已有表不改结构）")

        # 老库可能跳过过某个版本的存储列/索引：保留体检/修复入口
        for command in ("docstorage", "dbindex"):
            try:
                if command == "docstorage":
                    call_command(command, init=True)
                else:
                    call_command(command, check=True)
            except SystemExit:
                say(BAD, "结构体检", "%s 未通过；按提示执行修复命令" % command)
                return ["%s 未通过" % command]
            except Exception as exc:  # noqa: BLE001
                say(WARN, "结构体检", "%s：%s" % (command, str(exc)[:60]))
        return []

    # ------------------------------------------------------------------ 管理员
    def _ensure_admin(self, username: str, password: str, interactive: bool) -> list[str]:
        from core import rbac
        from core.auth import hash_password
        from core.models import OAUser

        print("\n[3/3] 管理员账号")
        # “管理员”= 任何具备 roles.manage 的账号（不依赖旧库 urole）
        managers = [u for u in OAUser.objects.order_by("id") if rbac.has_perm(u, "roles.manage")]
        if managers:
            say(OK, "已存在管理员", "%s（跳过创建）" % managers[0].username)
            return []

        if not username and interactive:
            username = input("  管理员用户名 [admin]：").strip() or "admin"
        if not password and interactive:
            import getpass

            password = getpass.getpass("  管理员口令（≥6 位）：")
        if not username or not password:
            say(WARN, "未提供账号", "可用 --admin-user/--admin-pass 指定；也可稍后用「用户与权限」新建")
            return []
        if len(password) < 6:
            say(BAD, "口令过短", "至少 6 位")
            return ["管理员口令过短"]
        if OAUser.objects.filter(username=username).exists():
            say(BAD, "用户名已存在", username)
            return ["管理员用户名已存在"]

        user = OAUser.objects.create(username=username, password=hash_password(password))
        rbac.set_user_group(user.id, "admin")
        rbac.set_legacy_urole(user.id, "admin")
        say(OK, "已创建管理员", "%s（身份组：admin，拥有全部权限）" % username)
        return []

    def handle(self, *args, **opts):
        check_only = opts["check"]
        interactive = not opts["yes"] and sys.stdin.isatty()

        print("=" * 66)
        print(" 稿件系统 v2 · 安装向导%s" % ("（仅自检）" if check_only else ""))
        print("=" * 66)

        problems = self._check_env()
        if problems or check_only:
            if check_only:
                print("\n自检结束：%s" % ("全部通过" if not problems else "存在问题"))
            else:
                print("\n自检未通过，已停止：%s" % "；".join(problems))
            if problems and not check_only:
                raise SystemExit(1)
            return

        if interactive and not check_only:
            answer = input("\n即将建表/补结构，继续？[Y/n] ").strip().lower()
            if answer not in ("", "y", "yes"):
                print("已取消")
                return

        errors = self._ensure_tables()
        if errors:
            raise SystemExit(1)

        errors = self._ensure_admin(opts["admin_user"], opts["admin_pass"], interactive)
        if errors:
            raise SystemExit(1)

        # 检索索引（幂等）：避免「代码已上线、DDL 未执行」时检索页 500
        from django.core.management import call_command

        print("\n检索索引：")
        call_command("searchsync", init=True)
        call_command("searchsync")

        print("\n" + "-" * 66)
        print("安装完成。下一步：")
        print("  1) 旧库数据迁入：python3 manage.py migrate_guide")
        print("  2) 启动服务：    python3 manage.py runserver 0.0.0.0:8000")
        print("  3) 首次登录后到「站点设置」确认站点名与评分上限")
        print("-" * 66)
