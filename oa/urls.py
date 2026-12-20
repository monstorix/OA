"""URL 总表。"""

import re

from django.conf import settings
from django.urls import include, path, re_path
from django.views.static import serve

urlpatterns = [
    path("", include("core.urls")),
]

# 开发期由 Django 只提供 `/media/site/`（Logo / 登录背景）；
# 模板文件在 `/media/output_tpl/`，只能经登录后的下载视图取，不能走媒体静态目录。
# 生产由 Apache 仅别名 `/media/site/` 并拒绝其余媒体路径（见 HANDOVER/08）。
if settings.DEBUG:
    media_site = r"^%s(?P<path>site/[^/]+)$" % re.escape(settings.MEDIA_URL.lstrip("/"))
    urlpatterns += [
        re_path(media_site, serve, {"document_root": settings.MEDIA_ROOT}),
    ]

# 全局 404（DEBUG=False 时生效）；见 core/views.not_found
handler404 = "core.views.not_found"
