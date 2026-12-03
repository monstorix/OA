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

API_VERSION = "1.3.0"


def page(request):
    """人类可读的接口说明页；公开访问，不涉及业务数据。"""
    return render(
        request,
        "core/api_docs.html",
        {
            "api_base": request.build_absolute_uri("/api/v1").rstrip("/"),
            "openapi_url": reverse("api_openapi"),
            "contract_version": "1.3",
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
            "title": "融媒体稿件系统 · 字幕工具 API",
            "version": API_VERSION,
            "description": (
                "只读 API。推荐流程：按播出日期拉取稿件列表，选择一篇后读取 "
                "`/docs/{id}/content?format=paragraphs`，本地客户端再按 `kind` / "
                "`role` / `marker` 分析正文、同期声、现场声并断句。API 会过滤正文开头"
                "重复的标题，不保存字幕时间码。token 除 scope 外还有 data_scope；"
                "列表只返回 token 可见的稿件，越权详情返回 404。"
            ),
        },
        "servers": [{"url": "/", "description": "当前站点"}],
        "tags": [
            {"name": "稿件", "description": "稿件列表、元数据与正文"},
            {"name": "串联单", "description": "串联单头与条目"},
        ],
        "security": [{"bearerAuth": []}],
        "paths": {
            "/api/v1/docs": {
                "get": {
                    "tags": ["稿件"],
                    "summary": "拉取稿件列表",
                    "description": (
                        "默认按 `id asc` 返回 token 可见范围内的未删除稿件。字幕工具通常传 "
                        "`gjdata_from` / `gjdata_to` 与 `status=1`。`updated_since` "
                        "只用于增量刷新，软删除不会改变 `modtime`，删除对账仍需定期全量拉取。"
                    ),
                    "operationId": "listDocs",
                    "x-oa-scopes": [SCOPE_DOCS_READ, SCOPE_DOCS_DELETED_READ],
                    "parameters": [
                        _param("page", "query", "页码，默认 1", schema={"type": "integer", "minimum": 1}, example=1),
                        _param("page_size", "query", "每页条数，默认 20，最大 100", schema={"type": "integer", "minimum": 1, "maximum": 100}, example=100),
                        _param("gjdata_from", "query", "播出日期起（含），YYYY-MM-DD", schema={"type": "string", "format": "date"}, example="2026-12-02"),
                        _param("gjdata_to", "query", "播出日期止（含），YYYY-MM-DD", schema={"type": "string", "format": "date"}, example="2026-12-02"),
                        _param("status", "query", "0 未审 / 1 已通过 / 2 未通过", schema={"type": "integer", "enum": [0, 1, 2]}, example=1),
                        _param("type", "query", "0 标准 / 1 新媒", schema={"type": "integer", "enum": [0, 1]}, example=0),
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
                                        "type": 0,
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
                                "type": 0,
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
                        "`format=paragraphs` 是字幕工具的主路径。`text` 保留段首标签，"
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
            "/api/v1/rundowns/{rundown_id}": {
                "get": {
                    "tags": ["串联单"],
                    "summary": "读取串联单头与条目",
                    "description": "如果客户端按某期节目进入，用此端点取得条目顺序与 doc_id。",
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
                                "colname": "",
                                "items": [{
                                    "sortno": 1,
                                    "item_type": 0,
                                    "doc_id": 10231,
                                    "colname": "本台消息",
                                    "title": "测试稿件",
                                    "reporter": "张三",
                                    "duration": "02:30",
                                    "source": "",
                                }],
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
                        "type": {"type": "integer", "enum": [0, 1]},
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
            },
        },
    }
    return JsonResponse(
        spec,
        json_dumps_params={"ensure_ascii": False, "indent": 2},
    )
