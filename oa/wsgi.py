"""WSGI 入口（生产用 gunicorn/uwsgi 调用）。"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings")

application = get_wsgi_application()
