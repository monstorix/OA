"""公共 API 说明页与 OpenAPI 3 描述。

说明页不要求登录，方便字幕客户端开发时直接对照；真正的 `/api/v1/` 端点仍由
`core.api.auth.api_endpoint` 校验 Bearer token。这里只描述只读契约，不输出真实令牌。
"""

from __future__ import annotations

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse

from core.api import (
    SCOPE_DOCS_DELETED_READ,
    SCOPE_DOCS_READ,
    SCOPE_DOCS_TEXT,
    SCOPE_RUNDOWNS_READ,
)

API_VERSION = "1.6.0"


def page(request):
    """人类可读的接口说明页；公开访问，不涉及业务数据。"""
    return render(
        request,
        "core/api_docs.html",
        {
            "api_base": request.build_absolute_uri("/api/v1").rstrip("/"),
            "openapi_url": reverse("api_openapi"),
            "contract_version": "1.6",
        },
    )


def _ref(name: str) -> dict:
    return {"$ref": "#/components/schemas/%s" % name}


def _error_response() -> dict:
    return {
        "description": "参数/鉴权/资源错误",
        "content": {
            "application/json": {
                "schema": _ref("ErrorResponse"),
                "example": {
                    "ok": False,
                    "error": {
                        "code": "invalid_param",
                        "message": "page_size 不能大于 100",
                    },
                },
            }
        },
    }


def _ok(schema: str, *, meta: bool = False, example: dict | None = None) -> dict:
    payload = {
        "description": "成功",
        "content": {"application/json": {"schema": _ref(schema)}},
    }
    if meta:
        payload["content"]["application/json"]["schema"] = {
            "allOf": [_ref(schema), {"$ref": "#/components/schemas/PageMetaEnvelope"}]
        }
    if example is not None:
        payload["content"]["application/json"]["example"] = example
    return payload


def _param(name: str, where: str, description: str, *, schema: dict,
           required: bool = False, example=None) -> dict:
    item = {
        "name": name,
        "in": where,
        "required": required,
        "description": description,
        "schema": schema,
    }
    if example is not None:
        item["example"] = example
    return item


def _common_errors() -> dict:
    return {
        "400": _error_response(),
        "401": _error_response(),
        "403": _error_response(),
        "404": _error_response(),
        "500": _error_response(),
    }


def openapi(request):
    """OpenAPI 3.0 描述；客户端可据此生成请求模型。"""
    spec = {
        "openapi": "3.0.3",
        "info": {
            "title": "融媒体稿件系统 · 开放 API",
            "version": API_VERSION,
            "description": (
                "只读内容数据 API，服务字幕制作、移动端、编排播控等接入方。"
                "推荐流程：按播出日期拉取稿件列表，或先查串联单列表再进入详情；"
                "选择一篇后读取 `/docs/{id}/content?format=paragraphs`，本地客户端再按 "
                "`kind` / `role` / `marker` 分析正文、同期声、现场声并断句。API 会过滤正文开头"
                "重复的标题，不保存字幕时间码。token 分服务令牌（固定 scope + data_scope）、"
                "个人访问令牌（PAT，绑定登录用户，范围按身份组权限实时计算）与 OAuth 2.0 access token"
                "（扩展设备码 / Web 授权码+PKCE，用户同意后按客户端当前允许 scope 与组权限实时计算）；"
                "列表只返回 token 可见的数据，越权详情返回 404。"
            ),
        },
        "servers": [{"url": "/", "description": "当前站点"}],
        "tags": [
            {"name": "稿件", "description": "稿件列表、元数据与正文"},
            {"name": "串联单", "description": "串联单列表与详情"},
            {"name": "字典", "description": "栏目与标签等只读字典"},
            {"name": "内容编发", "description": "供浏览器扩展使用的内容编发主题与渲染接口"},
        ],
        "security": [{"bearerAuth": []}],
        "paths": {
            "/api/v1/docs": {
                "get": {
                    "tags": ["稿件"],
                    "summary": "拉取稿件列表",
                    "description": (
                        "默认按 `id asc` 返回 token 可见范围内的未删除稿件。字幕/编排类客户端通常传 "
                        "`gjdata_from` / `gjdata_to` 与 `status=1`。`updated_since` "
                        "只用于增量刷新，软删除不会改变 `modtime`，删除对账仍需定期全量拉取。"
                    ),
                    "operationId": "listDocs",
                    "x-oa-scopes": [SCOPE_DOCS_READ, SCOPE_DOCS_DELETED_READ],
                    "parameters": [
                        _param("page", "query", "页码，默认 1", schema={"type": "integer", "minimum": 1}, example=1),
                        _param("page_size", "query", "每页条数，默认 20，最大 100", schema={"type": "integer", "minimum": 1, "maximum": 100}, example=100),
                        _param("q", "query", "标题关键词（模糊匹配），最多 100 字", schema={"type": "string"}, example="防汛"),
                        _param("gjdata_from", "query", "播出日期起（含），YYYY-MM-DD", schema={"type": "string", "format": "date"}, example="2026-12-02"),
                        _param("gjdata_to", "query", "播出日期止（含），YYYY-MM-DD", schema={"type": "string", "format": "date"}, example="2026-12-02"),
                        _param("status", "query", "0 未审 / 1 已通过 / 2 未通过", schema={"type": "integer", "enum": [0, 1, 2]}, example=1),
                        _param("platform", "query", "平台编码；与平台字典一致", schema={"type": "string"}, example="standard"),
                        _param("reporter", "query", "记者用户 ID", schema={"type": "integer", "minimum": 1}),
                        _param("tag", "query", "标签 ID", schema={"type": "integer", "minimum": 1}),
                        _param("updated_since", "query", "更新时间起（含），YYYY-MM-DD HH:MM:SS 或 YYYY-MM-DD", schema={"type": "string"}, example="2026-12-02 00:00:00"),
                        _param("include_deleted", "query", "传 1 时包含回收站稿件", schema={"type": "string", "enum": ["0", "1"]}, example="0"),
                    ],
                    "responses": {
                        "200": _ok(
                            "DocListResponse",
                            meta=True,
                            example={
                                "ok": True,
                                "data": {
                                    "items": [{
                                        "id": 10231,
                                        "title": "测试稿件",
                                        "gjdata": "2026-12-02",
                                        "status": 1,
                                        "review_stage": "编辑审核",
                                        "review_stage_order": 1,
                                        "review_round": 1,
                                        "review_outdated": False,
                                        "platform": {
                                            "code": "standard",
                                            "name": "标准",
                                            "doctype_label": "标准稿件",
                                        },
                                        "reporter": {"id": 12, "name": "张三"},
                                        "tags": [{"id": 7, "name": "专栏A", "kind": 3}],
                                        "ver": 3,
                                        "updated_at": "2026-12-02 09:12:00",
                                        "deleted_at": None,
                                        "content_url": "/api/v1/docs/10231/content",
                                        "paragraphs_url": "/api/v1/docs/10231/content?format=paragraphs",
                                    }]
                                },
                                "meta": {"page": 1, "page_size": 100, "total": 1, "pages": 1},
                            },
                        ),
                        **_common_errors(),
                    },
                }
            },
            "/api/v1/docs/{doc_id}": {
                "get": {
                    "tags": ["稿件"],
                    "summary": "读取单篇稿件元数据",
                    "operationId": "getDoc",
                    "x-oa-scopes": [SCOPE_DOCS_READ, SCOPE_DOCS_DELETED_READ],
                    "parameters": [
                        _param("doc_id", "path", "稿件 ID", required=True, schema={"type": "integer", "minimum": 1}),
                        _param("include_deleted", "query", "传 1 时可读取回收站稿件", schema={"type": "string", "enum": ["0", "1"]}),
                    ],
                    "responses": {
                        "200": _ok("DocDetailResponse", example={
                            "ok": True,
                            "data": {
                                "id": 10231,
                                "title": "测试稿件",
                                "gjdata": "2026-12-02",
                                "status": 1,
                                "review_stage": "编辑审核",
                                "review_stage_order": 1,
                                "review_round": 1,
                                "review_outdated": False,
                                "platform": {
                                    "code": "standard",
                                    "name": "标准",
                                    "doctype_label": "标准稿件",
                                },
                                "reporter": {"id": 12, "name": "张三"},
                                "tags": [],
                                "ver": 3,
                                "updated_at": "2026-12-02 09:12:00",
                                "deleted_at": None,
                                "content_url": "/api/v1/docs/10231/content",
                                "paragraphs_url": "/api/v1/docs/10231/content?format=paragraphs",
                                "etag": "1a2b3c4d5e6f7788",
                            },
                        }),
                        **_common_errors(),
                    },
                }
            },
            "/api/v1/docs/{doc_id}/content": {
                "get": {
                    "tags": ["稿件"],
                    "summary": "读取稿件全文",
                    "description": (
                        "`format=paragraphs` 是字幕/编排客户端的主路径。`text` 保留段首标签，"
                        "客户端用 `marker` 去掉标签；`kind` 区分 normal/sync/scene，"
                        "`role` 区分 lead/body/sync/scene/signature。"
                        "三种格式都会按 `config/semantic_rules.toml` 去掉正文开头与 "
                        "`DocTitle` 重复的标题行。"
                    ),
                    "operationId": "getDocContent",
                    "x-oa-scopes": [SCOPE_DOCS_TEXT, SCOPE_DOCS_DELETED_READ],
                    "parameters": [
                        _param("doc_id", "path", "稿件 ID", required=True, schema={"type": "integer", "minimum": 1}),
                        _param("format", "query", "html / plain / paragraphs，默认 html", schema={"type": "string", "enum": ["html", "plain", "paragraphs"], "default": "html"}, example="paragraphs"),
                        _param("sync", "query", "1 标记同期声/现场声，0 全部按 normal（role 仍保留）", schema={"type": "string", "enum": ["0", "1"], "default": "1"}, example="1"),
                        _param("include_deleted", "query", "传 1 时可读取回收站稿件", schema={"type": "string", "enum": ["0", "1"]}),
                    ],
                    "responses": {
                        "200": _ok("DocContentResponse", example={
                            "ok": True,
                            "data": {
                                "id": 10231,
                                "title": "测试稿件",
                                "gjdata": "2026-12-02",
                                "status": 1,
                                "review_stage": "编辑审核",
                                "review_stage_order": 1,
                                "review_round": 1,
                                "review_outdated": False,
                                "platform": {
                                    "code": "standard",
                                    "name": "标准",
                                    "doctype_label": "标准稿件",
                                },
                                "ver": 3,
                                "updated_at": "2026-12-02 09:12:00",
                                "etag": "1a2b3c4d5e6f7788",
                                "format": "paragraphs",
                                "paragraphs": [
                                    {"index": 1, "text": "【导语】今天上午……", "kind": "normal", "role": "lead", "marker": "【导语】"},
                                    {"index": 2, "text": "【同期声】现场施工画面……", "kind": "sync", "role": "sync", "marker": "【同期声】"},
                                    {"index": 3, "text": "【现场声】机器轰鸣……", "kind": "scene", "role": "scene", "marker": "【现场声】"},
                                    {"index": 4, "text": "记者/张三", "kind": "normal", "role": "signature", "marker": ""},
                                ],
                            },
                        }),
                        **_common_errors(),
                    },
                }
            },
            "/api/v1/rundowns": {
                "get": {
                    "tags": ["串联单"],
                    "summary": "拉取串联单列表",
                    "description": (
                        "按播出日期、栏目、状态、负责人或关键词查找串联单，返回 `id` 与条目数，"
                        "再用 `/rundowns/{id}` 读取条目。默认 `rdate desc, id desc`；"
                        "`data_scope.rundowns` 仍按栏目/指定 id 过滤。"
                    ),
                    "operationId": "listRundowns",
                    "x-oa-scopes": [SCOPE_RUNDOWNS_READ],
                    "parameters": [
                        _param("page", "query", "页码，默认 1", schema={"type": "integer", "minimum": 1}, example=1),
                        _param("page_size", "query", "每页条数，默认 20，最大 100", schema={"type": "integer", "minimum": 1, "maximum": 100}, example=20),
                        _param("rdate_from", "query", "播出日期起（含），YYYY-MM-DD", schema={"type": "string", "format": "date"}, example="2026-12-01"),
                        _param("rdate_to", "query", "播出日期止（含），YYYY-MM-DD", schema={"type": "string", "format": "date"}, example="2026-12-06"),
                        _param("col", "query", "栏目名精确匹配", schema={"type": "string"}, example="时政"),
                        _param("status", "query", "状态原值过滤（0 草稿/1 编排中/2 已定稿/3 已播/4 归档）", schema={"type": "integer"}, example=1),
                        _param("owner", "query", "负责人姓名包含", schema={"type": "string"}, example="张三"),
                        _param("kw", "query", "标题/栏目名包含，最多 50 字", schema={"type": "string"}, example="晚间"),
                    ],
                    "responses": {
                        "200": _ok(
                            "RundownListResponse",
                            meta=True,
                            example={
                                "ok": True,
                                "data": {
                                    "items": [{
                                        "id": 88,
                                        "rdate": "2026-12-02",
                                        "title": "晚间新闻",
                                        "status": 1,
                                        "status_key": "editing",
                                        "locked": False,
                                        "colname": "时政",
                                        "owner": "张三",
                                        "item_count": 12,
                                        "updated_at": "2026-12-02 18:10:00",
                                        "detail_url": "/api/v1/rundowns/88",
                                    }]
                                },
                                "meta": {"page": 1, "page_size": 20, "total": 1, "pages": 1},
                            },
                        ),
                        **_common_errors(),
                    },
                }
            },
            "/api/v1/rundowns/{rundown_id}": {
                "get": {
                    "tags": ["串联单"],
                    "summary": "读取串联单头与条目",
                    "description": (
                        "如果客户端按某期节目进入，用此端点取得条目顺序与 doc_id。"
                        "条目返回节目展示标题（`display_title` 同 `title`）、计划时长秒数与稿件当前摘要；"
                        "打印前缀由输出投影生成，不在接口中写回。"
                    ),
                    "operationId": "getRundown",
                    "x-oa-scopes": [SCOPE_RUNDOWNS_READ],
                    "parameters": [
                        _param("rundown_id", "path", "串联单 ID", required=True, schema={"type": "integer", "minimum": 1}),
                    ],
                    "responses": {
                        "200": _ok("RundownResponse", example={
                            "ok": True,
                            "data": {
                                "id": 88,
                                "rdate": "2026-12-02",
                                "title": "晚间新闻",
                                "status": 1,
                                "status_key": "editing",
                                "locked": False,
                                "colname": "",
                                "owner": "张三",
                                "remark": "",
                                "updated_at": "2026-12-02 18:10:00",
                                "items": [{
                                    "id": 901,
                                    "sortno": 1,
                                    "item_type": 0,
                                    "doc_id": 10231,
                                    "colname": "本台消息",
                                    "title": "测试稿件",
                                    "display_title": "测试稿件",
                                    "reporter": "张三",
                                    "duration": "02:30",
                                    "planned_duration_seconds": 150,
                                    "source": "标准",
                                    "remark": "",
                                    "updated_at": "2026-12-02 18:00:00",
                                    "doc": {
                                        "id": 10231,
                                        "title": "测试稿件",
                                        "status": 1,
                                        "status_text": "已通过",
                                        "review_stale": False,
                                        "deleted": False,
                                    },
                                }],
                            },
                        }),
                        **_common_errors(),
                    },
                }
            },
            "/api/v1/rundown-cols": {
                "get": {
                    "tags": ["字典"],
                    "summary": "读取栏目字典",
                    "description": (
                        "供客户端做筛选下拉与栏目名显示；只返回 `id/name/sortno`，"
                        "不暴露模板映射。token 的 `data_scope.rundowns` 受限时，"
                        "只返回可见串联单涉及的栏目。"
                    ),
                    "operationId": "listRundownCols",
                    "x-oa-scopes": [SCOPE_RUNDOWNS_READ],
                    "responses": {
                        "200": _ok("RundownColListResponse", example={
                            "ok": True,
                            "data": {"items": [
                                {"id": 3, "name": "时政", "sortno": 10},
                            ]},
                        }),
                        **_common_errors(),
                    },
                }
            },
            "/api/v1/tags": {
                "get": {
                    "tags": ["字典"],
                    "summary": "读取标签字典",
                    "description": (
                        "供客户端做筛选下拉；只返回 `id/name/kind`，不暴露颜色等站内展示字段。"
                        "`kind`：1 平台 / 2 类型 / 3 专栏 / 4 栏目。token 的 `data_scope.docs` 受限时，"
                        "只返回可见范围内的标签。"
                    ),
                    "operationId": "listTags",
                    "x-oa-scopes": [SCOPE_DOCS_READ],
                    "parameters": [
                        _param("kind", "query", "1 平台 / 2 类型 / 3 专栏 / 4 栏目", schema={"type": "integer", "enum": [1, 2, 3, 4]}, example=3),
                    ],
                    "responses": {
                        "200": _ok("TagListResponse", example={
                            "ok": True,
                            "data": {"items": [
                                {"id": 7, "name": "专栏A", "kind": 3},
                            ]},
                        }),
                        **_common_errors(),
                    },
                }
            },
            "/api/v1/themes": {
                "get": {
                    "tags": ["内容编发"],
                    "summary": "读取启用的编发主题",
                    "description": "只返回主题 key/label/builtin；CSS 编译与 tokens 不暴露给扩展。旧路径 /api/v1/wechat/themes 兼容保留。",
                    "operationId": "listThemes",
                    "x-oa-scopes": [SCOPE_DOCS_READ],
                    "responses": {
                        "200": _ok("ThemeListResponse", example={
                            "ok": True,
                            "data": {"items": [
                                {"key": "standard", "label": "标准通讯", "builtin": True},
                            ]},
                        }),
                        **_common_errors(),
                    },
                }
            },
            "/api/v1/render": {
                "post": {
                    "tags": ["内容编发"],
                    "summary": "渲染编发 HTML",
                    "description": (
                        "扩展按当前 token 可见范围读取单篇稿件，按主题与过滤参数返回内联样式 "
                        "`body_html`；不接收客户端任意正文/CSS，不写库。"
                        "`strip=1` 清洗段首标记时，`info_mode=speaker`（默认）保留同期声/现场声完整括号标记中的"
                        "职务、姓名及分隔冒号，`info_mode=content` 仅保留正文内容；`strip=0` 保留完整标记。"
                        "响应返回可手动套用样式的段落块 `blocks` 与当前主题样式目录 `style_catalog`；"
                        "可选 `block_styles`（JSON 对象，键为块 ID、值为样式目录 key）用于段落级手动样式覆盖，"
                        "可选 `exclude_blocks`（JSON 数组，列出不输出到 body_html 的块 ID，块仍返回在 blocks 中并标记 included=false）；"
                        "未知块/样式或非法 JSON 返回 400。旧路径 /api/v1/wechat/render 兼容保留。"
                    ),
                    "operationId": "renderDoc",
                    "x-oa-scopes": [SCOPE_DOCS_READ, SCOPE_DOCS_TEXT],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/x-www-form-urlencoded": {
                                "schema": {
                                    "type": "object",
                                    "required": ["doc_id"],
                                    "properties": {
                                        "doc_id": {"type": "integer", "minimum": 1},
                                        "theme": {"type": "string", "description": "内置 slug 或 custom:<id>；空表示自动匹配"},
                                        "strip": {"type": "string", "enum": ["0", "1"], "default": "1"},
                                        "info_mode": {
                                            "type": "string",
                                            "enum": ["speaker", "content"],
                                            "default": "speaker",
                                            "description": "段首标记清洗的信息保留度：speaker 保留职务/姓名及冒号；content 仅保留正文内容",
                                        },
                                        "exclude_roles": {
                                            "type": "array",
                                            "items": {"type": "string", "enum": ["lead", "sync", "scene", "signature"]},
                                        },
                                        "block_styles": {
                                            "type": "string",
                                            "description": "JSON 对象，段落块 ID → 样式目录 key（如 {\"b2\":\"sync\",\"b5\":\"marker:同期声\"}）；最多 500 项",
                                            "example": "{\"b2\":\"sync\"}",
                                        },
                                        "exclude_blocks": {
                                            "type": "string",
                                            "description": "JSON 数组，不输出到 body_html 的段落块 ID（如 [\"b3\"]）；块仍出现在 blocks 中并标记 included=false；最多 500 项",
                                            "example": "[\"b3\"]",
                                        },
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": _ok("RenderResponse", example={
                            "ok": True,
                            "data": {
                                "title": "测试稿件",
                                "body_html": "<section style=\"...\">...</section>",
                                "theme": {"key": "standard", "label": "标准通讯", "manual": False},
                                "source": {"id": 10231, "title": "测试稿件", "ver": 3, "updated_at": "2026-12-02 09:12:00"},
                                "style_catalog": [
                                    {"key": "marker:同期声", "label": "同期声（浅底色块）", "group": "keyword", "kind": "marker", "customized": True},
                                    {"key": "sync", "label": "同期声", "group": "paragraph", "kind": "paragraph", "customized": True},
                                    {"key": "body", "label": "正文", "group": "paragraph", "kind": "paragraph", "customized": False},
                                ],
                                "blocks": [
                                    {"id": "b1", "index": 0, "text": "导语内容…", "auto_style": "lead",
                                     "auto_label": "导语", "style_key": "sync", "style_label": "同期声",
                                     "manual": True, "overridable": True, "included": True},
                                ],
                                "stats": {
                                    "image_count": 1, "table_count": 0, "link_count": 0,
                                    "marker_count": 1, "marker_stripped": 1,
                                    "duplicate_title_removed": 0, "empty": False,
                                    "block_count": 1, "manual_style_count": 1,
                                    "hidden_block_count": 0,
                                },
                            },
                        }),
                        **_common_errors(),
                    },
                }
            },
        },
        "components": {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "Authorization: Bearer oa_...；明文只在签发时显示一次。",
                }
            },
            "schemas": {
                "ThemeListResponse": {
                    "type": "object",
                    "required": ["ok", "data"],
                    "properties": {
                        "ok": {"type": "boolean", "example": True},
                        "data": {
                            "type": "object",
                            "properties": {
                                "items": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "key": {"type": "string"},
                                            "label": {"type": "string"},
                                            "builtin": {"type": "boolean"},
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
                "RenderResponse": {
                    "type": "object",
                    "required": ["ok", "data"],
                    "properties": {
                        "ok": {"type": "boolean", "example": True},
                        "data": {
                            "type": "object",
                            "required": ["title", "body_html", "theme", "source", "stats"],
                            "properties": {
                                "title": {"type": "string"},
                                "body_html": {"type": "string"},
                                "theme": {
                                    "type": "object",
                                    "properties": {
                                        "key": {"type": "string"},
                                        "label": {"type": "string"},
                                        "manual": {"type": "boolean"},
                                    },
                                },
                                "source": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "integer"},
                                        "title": {"type": "string"},
                                        "ver": {"type": "integer"},
                                        "updated_at": {"type": "string"},
                                    },
                                },
                                "style_catalog": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "key": {"type": "string"},
                                            "label": {"type": "string"},
                                            "group": {"type": "string", "enum": ["paragraph", "keyword"]},
                                            "kind": {"type": "string", "enum": ["paragraph", "marker"]},
                                            "customized": {
                                                "type": "boolean",
                                                "description": "是否已定制并覆盖默认正文；已定制样式优先排列，默认正文置后",
                                            },
                                        },
                                    },
                                },
                                "blocks": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "string"},
                                            "index": {"type": "integer"},
                                            "text": {"type": "string"},
                                            "auto_style": {"type": "string"},
                                            "auto_label": {"type": "string"},
                                            "style_key": {"type": "string"},
                                            "style_label": {"type": "string"},
                                            "manual": {"type": "boolean"},
                                            "overridable": {"type": "boolean"},
                                            "included": {"type": "boolean"},
                                        },
                                    },
                                },
                                "stats": {
                                    "type": "object",
                                    "properties": {
                                        "image_count": {"type": "integer"},
                                        "table_count": {"type": "integer"},
                                        "link_count": {"type": "integer"},
                                        "marker_count": {"type": "integer"},
                                        "marker_stripped": {"type": "integer"},
                                        "duplicate_title_removed": {"type": "integer"},
                                        "empty": {"type": "boolean"},
                                        "block_count": {"type": "integer"},
                                        "manual_style_count": {"type": "integer"},
                                        "hidden_block_count": {"type": "integer"},
                                    },
                                },
                            },
                        },
                    },
                },
                "PageMeta": {
                    "type": "object",
                    "properties": {
                        "page": {"type": "integer"},
                        "page_size": {"type": "integer"},
                        "total": {"type": "integer"},
                        "pages": {"type": "integer"},
                    },
                },
                "PageMetaEnvelope": {
                    "type": "object",
                    "properties": {"meta": _ref("PageMeta")},
                },
                "ErrorResponse": {
                    "type": "object",
                    "required": ["ok", "error"],
                    "properties": {
                        "ok": {"type": "boolean", "example": False},
                        "error": {
                            "type": "object",
                            "required": ["code", "message"],
                            "properties": {
                                "code": {"type": "string"},
                                "message": {"type": "string"},
                            },
                        },
                    },
                },
                "DocListResponse": {
                    "type": "object",
                    "required": ["ok", "data"],
                    "properties": {
                        "ok": {"type": "boolean", "example": True},
                        "data": {
                            "type": "object",
                            "required": ["items"],
                            "properties": {
                                "items": {"type": "array", "items": _ref("Doc")},
                            },
                        },
                    },
                },
                "DocDetailResponse": {
                    "type": "object",
                    "required": ["ok", "data"],
                    "properties": {
                        "ok": {"type": "boolean", "example": True},
                        "data": _ref("Doc"),
                    },
                },
                "Doc": {
                    "type": "object",
                    "required": ["id", "title", "ver", "content_url", "paragraphs_url"],
                    "properties": {
                        "id": {"type": "integer"},
                        "title": {"type": "string"},
                        "gjdata": {"type": "string", "description": "播出日期 YYYY-MM-DD"},
                        "status": {"type": "integer", "enum": [0, 1, 2]},
                        "review_stage": {"type": "string", "description": "当前审核阶段名称；终审通过/未通过后为最后阶段"},
                        "review_stage_order": {"type": "integer", "description": "当前审核阶段序号"},
                        "review_round": {"type": "integer", "description": "审核轮次，重新提交后递增"},
                        "review_outdated": {"type": "boolean", "description": "通过后正文已改稿，等待复审确认"},
                        "platform": {
                            "type": "object",
                            "required": ["code", "name", "doctype_label"],
                            "properties": {
                                "code": {"type": "string", "description": "平台稳定编码"},
                                "name": {"type": "string", "description": "平台显示名称"},
                                "doctype_label": {"type": "string", "description": "输出模板中的稿件类型文本"},
                            },
                        },
                        "reporter": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "integer"},
                                "name": {"type": "string"},
                            },
                        },
                        "tags": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "integer"},
                                    "name": {"type": "string"},
                                    "kind": {"type": "integer"},
                                },
                            },
                        },
                        "ver": {"type": "integer"},
                        "updated_at": {"type": "string"},
                        "deleted_at": {"type": "string", "nullable": True},
                        "content_url": {"type": "string"},
                        "paragraphs_url": {"type": "string"},
                        "etag": {"type": "string", "description": "仅详情返回，可用于本地缓存比对"},
                    },
                },
                "DocContentResponse": {
                    "type": "object",
                    "required": ["ok", "data"],
                    "properties": {
                        "ok": {"type": "boolean", "example": True},
                        "data": {
                            "type": "object",
                            "required": ["id", "format", "ver"],
                            "properties": {
                                "id": {"type": "integer"},
                                "title": {"type": "string"},
                                "gjdata": {"type": "string"},
                                "status": {"type": "integer"},
                                "review_stage": {"type": "string"},
                                "review_stage_order": {"type": "integer"},
                                "review_round": {"type": "integer"},
                                "review_outdated": {"type": "boolean"},
                                "platform": {
                                    "type": "object",
                                    "properties": {
                                        "code": {"type": "string"},
                                        "name": {"type": "string"},
                                        "doctype_label": {"type": "string"},
                                    },
                                },
                                "ver": {"type": "integer"},
                                "updated_at": {"type": "string"},
                                "etag": {"type": "string"},
                                "format": {"type": "string", "enum": ["html", "plain", "paragraphs"]},
                                "content": {"type": "string", "description": "format=html/plain 时返回"},
                                "paragraphs": {
                                    "type": "array",
                                    "description": "format=paragraphs 时返回",
                                    "items": _ref("Paragraph"),
                                },
                            },
                        },
                    },
                },
                "Paragraph": {
                    "type": "object",
                    "required": ["index", "text", "kind", "role", "marker"],
                    "properties": {
                        "index": {"type": "integer", "description": "1-based，版本内稳定"},
                        "text": {"type": "string", "description": "原始段落，保留段首标签"},
                        "kind": {
                            "type": "string",
                            "enum": ["normal", "sync", "scene"],
                            "description": "normal 正文/解说；sync 同期声；scene 现场声",
                        },
                        "role": {
                            "type": "string",
                            "enum": ["lead", "body", "sync", "scene", "signature"],
                            "description": "lead 导语；body 正文；signature 末尾署名（字幕应跳过）",
                        },
                        "marker": {"type": "string", "description": "段首标签原文，没有则为空串"},
                    },
                },
                "RundownResponse": {
                    "type": "object",
                    "required": ["ok", "data"],
                    "properties": {
                        "ok": {"type": "boolean", "example": True},
                        "data": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "integer"},
                                "rdate": {"type": "string"},
                                "title": {"type": "string"},
                                "status": {"type": "integer"},
                                "colname": {"type": "string"},
                                "items": {"type": "array", "items": {"type": "object"}},
                            },
                        },
                    },
                },
                "RundownListResponse": {
                    "type": "object",
                    "required": ["ok", "data"],
                    "properties": {
                        "ok": {"type": "boolean", "example": True},
                        "data": {
                            "type": "object",
                            "required": ["items"],
                            "properties": {
                                "items": {
                                    "type": "array",
                                    "items": _ref("RundownListItem"),
                                },
                            },
                        },
                    },
                },
                "RundownListItem": {
                    "type": "object",
                    "required": ["id", "rdate", "title", "detail_url"],
                    "properties": {
                        "id": {"type": "integer"},
                        "rdate": {"type": "string", "description": "播出日期 YYYY-MM-DD"},
                        "title": {"type": "string"},
                        "status": {"type": "integer"},
                        "colname": {"type": "string"},
                        "item_count": {"type": "integer"},
                        "updated_at": {"type": "string"},
                        "detail_url": {"type": "string"},
                    },
                },
                "RundownColListResponse": {
                    "type": "object",
                    "required": ["ok", "data"],
                    "properties": {
                        "ok": {"type": "boolean", "example": True},
                        "data": {
                            "type": "object",
                            "required": ["items"],
                            "properties": {
                                "items": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "integer"},
                                            "name": {"type": "string"},
                                            "sortno": {"type": "integer"},
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
                "TagListResponse": {
                    "type": "object",
                    "required": ["ok", "data"],
                    "properties": {
                        "ok": {"type": "boolean", "example": True},
                        "data": {
                            "type": "object",
                            "required": ["items"],
                            "properties": {
                                "items": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "integer"},
                                            "name": {"type": "string"},
                                            "kind": {"type": "integer", "enum": [1, 2, 3]},
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
            },
        },
    }
    # 旧 `/api/v1/wechat/*` 兼容别名：保留相同描述并标记 deprecated。
    for old_path, new_path in (
        ("/api/v1/wechat/themes", "/api/v1/themes"),
        ("/api/v1/wechat/render", "/api/v1/render"),
    ):
        for method, operation in spec["paths"][new_path].items():
            spec["paths"].setdefault(old_path, {})[method] = {
                **operation,
                "deprecated": True,
                "operationId": operation["operationId"] + "Legacy",
            }
    return JsonResponse(
        spec,
        json_dumps_params={"ensure_ascii": False, "indent": 2},
    )
