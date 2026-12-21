"""公众号排版路由：扩展指引/下载与极简主题管理。"""

from django.urls import path

from core import wechat_views

urlpatterns = [
    path("", wechat_views.wechat_guide, name="wechat_guide"),
    path("extension/<str:browser>/download/",
         wechat_views.wechat_extension_download, name="wechat_extension_download"),
    path("styles/", wechat_views.wechat_styles, name="wechat_styles"),
    path("styles/preview/", wechat_views.wechat_style_preview, name="wechat_style_preview"),
]
