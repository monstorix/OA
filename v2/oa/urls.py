"""URL 总表。"""

from django.urls import include, path

urlpatterns = [
    path("", include("core.urls")),
]
