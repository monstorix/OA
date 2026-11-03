"""URL 总表。"""

from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

urlpatterns = [
    path("", include("core.urls")),
]

# 开发期直接由 Django 提供上传的媒体文件（Logo / 登录背景）；
# 生产由 nginx 的 `location /media/` 接管（见 08-旧站下线清单）。
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# 全局 404（DEBUG=False 时生效）；见 core/views.not_found
handler404 = "core.views.not_found"
