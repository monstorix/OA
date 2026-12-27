"""核心域路由。"""

from django.urls import include, path

from core import (
    account_views,
    api_docs,
    apitoken_views,
    column_views,
    oauth_admin_views,
    oauth_views,
    pat_views,
    publish_views,
    review_views,
    roles_views,
    score_views,
    search_views,
    syslog_views,
    user_views,
    views,
)

urlpatterns = [
    path("", views.home, name="home"),
    path("search/", search_views.doc_search, name="doc_search"),
    path("register/", account_views.register_view, name="register"),
    path("findpass/", account_views.findpass_view, name="findpass"),
    path("myinfo/", account_views.myinfo_view, name="myinfo"),
    path("account/tokens/", pat_views.account_tokens, name="account_tokens"),
    path("account/authorizations/", oauth_views.authorizations, name="account_authorizations"),
    path("oauth/authorize", oauth_views.authorize, name="oauth_authorize"),
    path("oauth/authorize/", oauth_views.authorize),
    path("oauth/device", oauth_views.device, name="oauth_device"),
    path("oauth/device/", oauth_views.device),
    path("oauth/device_authorization", oauth_views.device_authorization,
         name="oauth_device_authorization"),
    path("oauth/token", oauth_views.token_endpoint, name="oauth_token"),
    path("oauth/revoke", oauth_views.revoke_endpoint, name="oauth_revoke"),
    path("docs/", include("core.docs_urls")),
    path("publish/", include("core.publish_urls")),
    path("wechat/", publish_views.legacy_wechat_redirect),
    path("wechat/<path:rest>", publish_views.legacy_wechat_redirect),
    # 公开说明页与 OpenAPI 描述（不鉴权；真正的 /api/v1/ 仍校验 Bearer token）
    path("api/", api_docs.page, name="api_docs"),
    path("api/openapi.json", api_docs.openapi, name="api_openapi"),
    path("api/openapi/", api_docs.openapi),
    path("api/v1/", include("core.api_urls")),
    path("tags/", include("core.tags_urls")),
    path("columns/", column_views.column_list, name="columns_list"),
    path("rundown/", include("core.rundown_urls")),
    path("docform/", include("core.docform_urls")),
    path("templates/", include("core.template_urls")),
    path("scores/", score_views.score_page, name="scores"),
    path("scores/save/", score_views.score_save, name="scores_save"),
    path("scores/report/", score_views.score_report, name="score_report"),
    path("users/", include("core.user_urls")),
    path("roles/", roles_views.roles_page, name="roles_page"),
    path("review/", review_views.review_flows, name="review_flows"),
    path("manage/", user_views.manage_home, name="manage_home"),
    path("logs/", syslog_views.system_logs, name="system_logs"),
    path("site/", user_views.site_settings, name="site_settings"),
    path("api-tokens/", apitoken_views.api_tokens, name="api_tokens"),
    path("api-tokens/oauth/", oauth_admin_views.oauth_clients, name="oauth_clients"),
    path("api-tokens/oauth/new/", oauth_admin_views.oauth_client_new, name="oauth_client_new"),
    path(
        "api-tokens/oauth/<int:client_id>/edit/",
        oauth_admin_views.oauth_client_edit,
        name="oauth_client_edit",
    ),
    path("api-tokens/new/", apitoken_views.api_token_new, name="api_token_new"),
    path(
        "api-tokens/<int:token_id>/edit/",
        apitoken_views.api_token_edit,
        name="api_token_edit",
    ),
    # 旧浏览器承接页（中间件命中 IE 时就地渲染；此路由供「仍要访问」与直链使用）
    path("legacy/", views.legacy_page, name="legacy"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("healthz", views.health, name="health"),
    path("keepalive/", views.keepalive, name="keepalive"),
]

# 品牌错误页（DEBUG=False 时生效）
handler403 = "core.views.brand_403"
handler404 = "core.views.brand_404"
handler500 = "core.views.brand_500"
