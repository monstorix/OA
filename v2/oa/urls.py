"""URL 总表。"""

from django.urls import include, path

urlpatterns = [
    path("", include("core.urls")),
]

# 全局 404（DEBUG=False 时生效）；见 core/views.not_found
handler404 = "core.views.not_found"
