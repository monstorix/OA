"""Django 配置 —— OA 新栈（v2）。

设计要点：
1. 代码与旧站 ASP 同仓但独立目录；两栈共用同一 MariaDB，按模块灰度切换。
2. 数据库口令不入仓库：优先取 MYSQL_* 环境变量（与引擎一致），
   否则读引擎 /opt/axonasp/config/axonasp.toml 的 [g3db] 段。
3. 会话用签名 Cookie，基础阶段不向共享库新增任何表（零 migrate）。
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent      # .../OA/v2
REPO_DIR = BASE_DIR.parent                             # .../OA（旧站 webroot）


def _load_secret_key() -> str:
    """密钥优先取环境变量；否则本地生成并持久化（.secret_key 已 gitignore）。"""
    env_key = os.environ.get("OA_SECRET_KEY", "").strip()
    if env_key:
        return env_key
    key_file = BASE_DIR / ".secret_key"
    if key_file.exists():
        saved = key_file.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    from django.core.management.utils import get_random_secret_key

    generated = get_random_secret_key()
    key_file.write_text(generated, encoding="utf-8")
    return generated


def _engine_db_conf() -> dict:
    """复用引擎 [g3db] 配置，避免在仓库里保存数据库口令。"""
    toml_path = Path(
        os.environ.get("AXONASP_CONFIG", "/opt/axonasp/config/axonasp.toml")
    )
    conf: dict = {}
    try:
        with toml_path.open("rb") as fh:
            conf = tomllib.load(fh).get("g3db", {})
    except (OSError, tomllib.TOMLDecodeError):
        conf = {}
    return {
        "name": os.environ.get("MYSQL_DATABASE") or conf.get("mysql_database") or "gjxt",
        "user": os.environ.get("MYSQL_USER") or conf.get("mysql_user") or "gjxt",
        "password": os.environ.get("MYSQL_PASS") or conf.get("mysql_pass") or "",
        "host": os.environ.get("MYSQL_HOST") or conf.get("mysql_host") or "127.0.0.1",
        "port": int(os.environ.get("MYSQL_PORT") or conf.get("mysql_port") or 3306),
    }


_db = _engine_db_conf()

SECRET_KEY = _load_secret_key()
DEBUG = os.environ.get("OA_DEBUG", "1") == "1"
ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("OA_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if h.strip()
]

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "core.middleware.CurrentUserMiddleware",
    # 旧浏览器（IE/旧 EdgeHTML）就地渲染承接页；放最后，此时 request.user 已就绪
    "core.middleware.LegacyBrowserMiddleware",
]

APP_VERSION = "2.0.0"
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

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": _db["name"],
        "USER": _db["user"],
        "PASSWORD": _db["password"],
        "HOST": _db["host"],
        "PORT": str(_db["port"]),
        "OPTIONS": {"charset": "utf8mb4"},
        "CONN_MAX_AGE": 60,
    }
}

# —— 会话：签名 Cookie，无需建表（旧库零改动）——
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
SESSION_COOKIE_NAME = "oav2sid"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 8
CSRF_COOKIE_NAME = "oav2csrf"
CSRF_COOKIE_HTTPONLY = False
LOGIN_URL = "/login/"

# —— 国际化和时区（与旧站同口径：本地时间、无时区换算）——
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = False

# —— 静态资源：直接复用旧站现有 css/js/vendor，避免复制粘贴 ——
STATIC_URL = "/static/"
STATICFILES_DIRS = [
    BASE_DIR / "static",
    REPO_DIR / "css",
    REPO_DIR / "js",
    REPO_DIR / "vendor",
    REPO_DIR / "res_import",
]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# 与旧站 G3Crypto.HashPassword 同口径（cost=10，前缀 $2a$）
PASSWORD_BCRYPT_ROUNDS = 10

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
}
