"""内容编发路由：扩展指引/下载与编发主题管理；旧 /wechat/ 入口由 urls.py 重定向。"""

from django.urls import path

from core import publish_views

urlpatterns = [
    path("", publish_views.publish_guide, name="publish_guide"),
    path("extension/<str:browser>/download/",
         publish_views.publish_extension_download, name="publish_extension_download"),
    path("extension/<str:browser>/status/",
         publish_views.publish_extension_status, name="publish_extension_status"),
    path("styles/", publish_views.publish_styles, name="publish_styles"),
    path("styles/preview/", publish_views.publish_style_preview, name="publish_style_preview"),
]
