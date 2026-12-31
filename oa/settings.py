"""Django 配置 —— OA 新栈（v2）。

设计要点：
1. 代码与旧站 ASP 同仓但独立目录；两栈共用同一 MariaDB，按模块灰度切换。
2. 数据库口令不入仓库：优先取 `MYSQL_*` 环境变量；如需文件，用**本项目自己的**
   `OA_DB_CONFIG`（TOML 的 `[db]` 段）。不再读 axonasp 的配置——旧站下线时
   axonasp 会被卸载，新栈不能把启动依赖挂在它身上。
3. 会话用签名 Cookie，不引入 `django_session` / `auth_*` 等框架表。
   HANDOVER/13 阶段 1 起，业务结构由 `core/migrations` 表达；已有库首次
   `migrate` 只登记状态、不改结构（见 `core/migrations/0001_initial.py`）。
"""

from __future__ import annotations

import mimetypes
import os
import sys
import tomllib
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured


def _running_gunicorn() -> bool:
    """是否由 gunicorn 加载（argv 可能是 python + gunicorn，也可能是 gunicorn 本身）。"""
    return "gunicorn" in " ".join(sys.argv[:3]).lower()


def _env_int(name: str, default: int) -> int:
    """读取整型环境变量；非法值回落默认，避免部署环境小错误导致启动失败。"""
    try:
        return max(0, int(os.environ.get(name, str(default))))
    except ValueError:
        return default

# 部分发行版的 MIME 库没有 .mjs/.wasm 映射，Django staticfiles 会退成
# application/octet-stream，浏览器随后以“模块 MIME 类型不允许”拒绝加载 PDF.js。
# Apache 直出静态时仍需在服务器侧补同样的映射（见 HANDOVER/08 A4）。
mimetypes.add_type("text/javascript", ".mjs", strict=True)
mimetypes.add_type("application/wasm", ".wasm", strict=True)

BASE_DIR = Path(__file__).resolve().parent.parent      # 仓库根（manage.py 所在处）


def _load_secret_key() -> str:
    """密钥优先取环境变量；否则本地生成并持久化（.secret_key 已 gitignore）。"""
    env_key = os.environ.get("OA_SECRET_KEY", "").strip()
    if env_key:
        return env_key
    key_file = BASE_DIR / ".secret_key"
    if key_file.exists():
        try:
            key_file.chmod(0o600)
        except OSError:
            pass
        saved = key_file.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    from django.core.management.utils import get_random_secret_key

    generated = get_random_secret_key()
    key_file.write_text(generated, encoding="utf-8")
    try:
        key_file.chmod(0o600)
    except OSError:
        pass
    return generated


def _engine_db_conf() -> dict:
    """数据库连接：`MYSQL_*` 环境变量 → `OA_DB_CONFIG`（本项目 TOML 的 [db] 段）→ 本机默认。

    历史上曾回退读 axonasp 的 `[g3db]`：那套工具在旧站下线时会一起卸载，
    新栈不能依赖它。如需文件式配置，请自建 `config/db.toml`（不进仓库）：

        [db]
        name = "gjxt"
        user = "gjxt"
        password = "..."
        host = "127.0.0.1"
        port = 3306
    """
    conf: dict = {}
    explicit_cfg = os.environ.get("OA_DB_CONFIG", "").strip()

    # OA_DB_CONFIG 显式指定 → 读它；否则读开发便利的 config/db.toml。
    # 注意：生产若只注入部分 MYSQL_*，缺的项会从该文件补齐，可能混入测试机配置。
    # 下面的生产校验会拒绝这种混用（见 sources 计算之后）。
    cfg_path = explicit_cfg or str(BASE_DIR / "config" / "db.toml")
    try:
        with Path(cfg_path).expanduser().open("rb") as fh:
            conf = tomllib.load(fh).get("db", {})
    except (OSError, tomllib.TOMLDecodeError):
        conf = {}
    def _pick(env_keys, toml_key, default):
        """env（多个别名按序尝试）→ TOML → 默认；返回 (值, 来源)。"""
        for key in env_keys:
            value = os.environ.get(key, "").strip()
            if value:
                return value, "env"
        if conf.get(toml_key) not in (None, ""):
            return conf[toml_key], "toml"
        return default, "default"

    name, name_src = _pick(("MYSQL_DATABASE",), "name", "gjxt")
    user, user_src = _pick(("MYSQL_USER",), "user", "gjxt")
    # 口令接受两种惯用名：MYSQL_PASSWORD 与 MYSQL_PASS（历史写法）
    password, pass_src = _pick(("MYSQL_PASSWORD", "MYSQL_PASS"), "password", "")
    host, host_src = _pick(("MYSQL_HOST",), "host", "127.0.0.1")
    port_raw, port_src = _pick(("MYSQL_PORT",), "port", "3306")
    sources = {
        "name": name_src, "user": user_src, "password": pass_src,
        "host": host_src, "port": port_src,
    }
    # 生产禁止静默回退到内置默认值/测试库：gunicorn 不读 .env，只靠 systemd
    # EnvironmentFile；若该文件缺失，旧实现会悄悄连到 gjxt 测试库（曾导致 1698）。
    # OA_PG_ONLY=1 由 oa.settings_postgres 自动设置：灰度只读实例最终 DATABASES
    # 会被整个替换成 PG，不应强迫它再配一份 MariaDB 凭据。
    is_gunicorn = _running_gunicorn()
    pg_only = os.environ.get("OA_PG_ONLY", "") == "1"
    if (os.environ.get("OA_DEBUG", "0") == "0" or is_gunicorn):
        if is_gunicorn and os.environ.get("OA_DEBUG", "0") == "1":
            raise ImproperlyConfigured(
                "gunicorn 下 OA_DEBUG 不得为 1：请检查 systemd EnvironmentFile；调试模式不应对外服务。"
            )
        if not pg_only:
            missing = [key for key in ("name", "user") if sources[key] == "default"]
            if missing:
                raise ImproperlyConfigured(
                    "生产数据库配置缺失（%s 使用内置默认值）。请在 systemd 的 "
                    "EnvironmentFile 提供 MYSQL_*，或设置 OA_DB_CONFIG 指向目标 TOML；"
                    "不要只在 manage.py 的临时 shell 里 export。" % "、".join(missing)
                )
            if (not explicit_cfg and any(src == "toml" for src in sources.values())):
                raise ImproperlyConfigured(
                    "生产环境禁止隐式读取 %s。请设置 OA_DB_CONFIG 指向生产专用 TOML，"
                    "或完整提供 MYSQL_*（gunicorn 的 systemd EnvironmentFile）。"
                    % cfg_path
                )
            if (name == "gjxt" and user == "gjxt"
                    and os.environ.get("OA_ALLOW_DEV_DB", "") != "1"):
                raise ImproperlyConfigured(
                    "生产环境解析到开发/测试库 gjxt@gjxt（来源：%s）。请检查 "
                    "config/db.toml 是否被测试机文件覆盖，或 gunicorn 是否缺少 "
                    "EnvironmentFile；如确为生产库，设 OA_ALLOW_DEV_DB=1 后重启。"
                    % (sources.get("name"),)
                )
    return {
        "name": name,
        "user": user,
        "password": password,
        "host": host,
        "port": int(port_raw),
        # install --check 用：显示每项来自哪里，便于排查「似乎没读 env」
        "_sources": sources,
        # 只有真正有键取自 TOML 时才算「使用了文件」，避免启动日志误导
        "_file": cfg_path if any(src == "toml" for src in sources.values()) else "",
    }


_db = _engine_db_conf()

SECRET_KEY = _load_secret_key()
# 默认关闭调试（未显式设置 OA_DEBUG=1 时）；本地开发请在 .env 里显式置 1。
DEBUG = os.environ.get("OA_DEBUG", "0") == "1"
ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("OA_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if h.strip()
]

# 反代/灰度入口的 Origin 白名单（Django 4+ 的 CSRF 校验）。
# 正常情况下 Apache 用 `ProxyPreserveHost On` 保留 Host 即可；多域名/HTTPS 入口
# 可显式设置 OA_CSRF_TRUSTED_ORIGINS=http://IP:8088,https://oa.example.com。
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("OA_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "core",
]

MIDDLEWARE = [
    # 慢请求日志放最外层：能测到整条链路（含其它中间件）
    "core.middleware.SlowRequestMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # 旧浏览器（IE/旧 EdgeHTML）就地渲染承接页；放最后，此时 request.user 已就绪
    "core.middleware.LegacyBrowserMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

APP_VERSION = "2.7.1"
# 并行试运行：与旧 ASP 站共用同一库、同时对外服务时置 1（页脚会提示，避免误以为已完全切换）
PARALLEL_MODE = os.environ.get("OA_PARALLEL", "0") == "1"


ROOT_URLCONF = "oa.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "core.context_processors.site",
            ],
        },
    },
]

WSGI_APPLICATION = "oa.wsgi.application"

# 每项数据库配置的来源（env/toml/default），供 install --check 显示；
# 单独存放，避免非标准键混进 DATABASES 传给数据库后端。
def _db_options() -> dict:
    """连接选项。`OA_DB_TIMEOUT`（秒）开启单条语句上限，防「查询挂住 → 网关 504」。

    MariaDB 用 `max_statement_time`（秒）；MySQL 8 对应 `max_execution_time`（毫秒），
    本项目跑 MariaDB，故用前者。默认不设：迁移/维护类长任务不受影响。
    """
    options = {"charset": "utf8mb4"}
    limit = os.environ.get("OA_DB_TIMEOUT", "").strip()
    if limit:
        try:
            options["init_command"] = "SET SESSION max_statement_time=%s" % float(limit)
        except ValueError:
            pass
    return options


DB_CONF_SOURCES = _db.pop("_sources")
# 实际读取到的 TOML 路径（未读到文件时为空）；启动日志/自检用它定位目标库来源
DB_CONF_FILE = _db.pop("_file", "")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": _db["name"],
        "USER": _db["user"],
        "PASSWORD": _db["password"],
        "HOST": _db["host"],
        "PORT": str(_db["port"]),
        "OPTIONS": _db_options(),
        "CONN_MAX_AGE": 60,
    }
}

# —— 会话：签名 Cookie，无需建表（旧库零改动）——
# 认证走自定义 backend + Django 原生 login/authenticate；会话 hash 绑定
# 口令 + session_version，改密/强制下线即可让旧 Cookie 失效。
AUTHENTICATION_BACKENDS = ["core.auth_backend.OAUserBackend"]
AUTH_USER_MODEL = "core.OAUser"
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "core.hashers.BCrypt2aPasswordHasher",
    "core.hashers.LegacyMD5PasswordHasher",
]
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
X_FRAME_OPTIONS = "SAMEORIGIN"  # 预览弹层为同源 iframe，不受影响
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"

# —— 部署加固：上线机设置 OA_HTTPS=1（Apache 终止 TLS 后反代）时启用 ——
# 本地开发不设该变量，行为不变。
OA_HTTPS = os.environ.get("OA_HTTPS", "") == "1"
# HTTPS 部署下 OAuth 仅允许本机回环地址登记 http 回调，其余必须是 https。
REQUIRE_HTTPS_REDIRECT_URI = OA_HTTPS
if OA_HTTPS:
    SECURE_SSL_REDIRECT = False  # TLS 由 Apache 强制，应用层不再重定向以免环路
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# 仅在反向代理（Apache）会覆盖/追加客户端 IP 头时打开。
# 默认关闭：直连 Django 时请求方可自由伪造 X-Real-IP / X-Forwarded-For。
TRUST_PROXY_HEADERS = os.environ.get("OA_TRUST_PROXY", "0") == "1"

# 浏览器扩展 CORS：配置后只放行精确匹配的 origin（逗号分隔）；
# 未配置时保留对 chrome-extension:// / moz-extension:// 协议的兼容放行。
EXTENSION_CORS_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("OA_EXTENSION_CORS_ORIGINS", "").split(",")
    if origin.strip()
]
# Private-Network 预检默认关闭，只有扩展确需访问内网地址时再显式开启。
API_ALLOW_PRIVATE_NETWORK = os.environ.get("OA_API_ALLOW_PRIVATE_NETWORK", "0") == "1"

# 限流（次/分钟）：API 按令牌、按来源 IP 双维度；OAuth 端点按来源 IP。
API_RATE_LIMIT_PER_MINUTE = _env_int("OA_API_RATE_LIMIT_PER_MINUTE", 300)
API_IP_RATE_LIMIT_PER_MINUTE = _env_int("OA_API_IP_RATE_LIMIT_PER_MINUTE", 600)
OAUTH_RATE_LIMIT_PER_MINUTE = _env_int("OA_OAUTH_RATE_LIMIT_PER_MINUTE", 240)
# 权限快照跨请求共享缓存 TTL（秒）；权限变更会立即递增版本失效。
RBAC_SNAPSHOT_CACHE_TTL = _env_int("OA_RBAC_CACHE_TTL", 30)

# Cookie 不按端口隔离：正式站 :80 与灰度 :8088 同域时，同名 Cookie 会互相覆盖。
# 灰度实例应通过环境变量改成独立名字，避免登录态/CSRF 互踢。
SESSION_COOKIE_NAME = os.environ.get("OA_SESSION_COOKIE_NAME", "oav2sid")
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 8
CSRF_COOKIE_NAME = os.environ.get("OA_CSRF_COOKIE_NAME", "oav2csrf")
CSRF_COOKIE_HTTPONLY = False
LOGIN_URL = "/login/"

# —— 国际化和时区（与旧站同口径：本地时间、无时区换算）——
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = False

# —— 静态资源：v2 自包含（bootstrap / icons / 业务脚本都在 static/ 下）——
# 旧 ASP 站的 css/js/vendor 已随 v1 归档为 tag v1.0-final，不再参与 v2 部署。
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# 缓存：默认 Django LocMem，可通过环境变量切换为文件/Redis 等共享后端。
CACHES = {
    "default": {
        "BACKEND": os.environ.get(
            "OA_CACHE_BACKEND", "django.core.cache.backends.locmem.LocMemCache"
        ),
        "LOCATION": os.environ.get("OA_CACHE_LOCATION", "oa-local"),
        "TIMEOUT": int(os.environ.get("OA_CACHE_TIMEOUT", "60")),
    },
}

# 与旧站 G3Crypto.HashPassword 同口径（cost=10，前缀 $2a$）
PASSWORD_BCRYPT_ROUNDS = 10

# 日志统一走 stderr：gunicorn 的 error.log 收 stderr，systemd 下即进 journal
# （查看：journalctl -u oa -n 100 --no-pager）。不额外写文件，避免轮转负担。
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "oa": {
            "format": "%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "oa"},
    },
    "loggers": {
        # 业务日志独立命名空间，便于按 oa.* 过滤；仍输出到同一 stderr
        "oa": {"handlers": ["console"], "level": "INFO", "propagate": False},
        # Django 的 4xx/5xx（含 handler500）统一进 journal
        # 4xx（含 403/404）不进 journal：403 由 require_perm 记一行审计，404 有 Apache
        # access log；只要 5xx 带栈，避免正常越权把日志刷满
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
}
