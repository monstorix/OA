"""内容编发路由：扩展指引/下载与编发主题管理；旧 /wechat/ 入口由 urls.py 重定向。"""

from django.urls import path

from core import publish_designer_views, publish_views

urlpatterns = [
    path("", publish_views.publish_guide, name="publish_guide"),
    path("extension/<str:browser>/download/",
         publish_views.publish_extension_download, name="publish_extension_download"),
    path("extension/<str:browser>/status/",
         publish_views.publish_extension_status, name="publish_extension_status"),
    path("styles/", publish_views.publish_styles, name="publish_styles"),
    path("styles/designer/", publish_designer_views.designer_page,
         name="publish_style_designer"),
    path("styles/designer/bootstrap/", publish_designer_views.designer_bootstrap,
         name="publish_designer_bootstrap"),
    path("styles/designer/preview/", publish_designer_views.designer_preview,
         name="publish_designer_preview"),
    path("styles/designer/save/", publish_designer_views.designer_save,
         name="publish_designer_save"),
    path("styles/designer/reset/", publish_designer_views.designer_reset_preset,
         name="publish_designer_reset_preset"),
]
