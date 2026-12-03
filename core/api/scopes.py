"""API 能力目录（scope）。

scope 只回答“能做什么”，不回答“能看哪些行”；行级范围在
``ApiToken.data_scope``，由 ``core.api.policy`` 解释。
"""

from __future__ import annotations

SCOPE_DOCS_READ = "docs.read"
SCOPE_DOCS_TEXT = "docs.text"
SCOPE_DOCS_DELETED_READ = "docs.deleted.read"
SCOPE_RUNDOWNS_READ = "rundowns.read"

# 顺序就是管理页的展示顺序；新增 scope 必须同时补 label 与说明。
ALL_SCOPES = (
    SCOPE_DOCS_READ,
    SCOPE_DOCS_TEXT,
    SCOPE_DOCS_DELETED_READ,
    SCOPE_RUNDOWNS_READ,
)

SCOPE_CATALOG = {
    SCOPE_DOCS_READ: {
        "label": "稿件元数据",
        "group": "稿件",
        "description": "列表、详情、标签、记者、状态等元数据",
    },
    SCOPE_DOCS_TEXT: {
        "label": "稿件正文",
        "group": "稿件",
        "description": "html / plain / paragraphs 正文",
    },
    SCOPE_DOCS_DELETED_READ: {
        "label": "回收站同步",
        "group": "稿件",
        "description": "允许 include_deleted=1 读取回收站稿件",
    },
    SCOPE_RUNDOWNS_READ: {
        "label": "播出串联单",
        "group": "串联单",
        "description": "串联单头与条目",
    },
}


def label_for(scope: str) -> str:
    item = SCOPE_CATALOG.get(scope)
    return item["label"] if item else scope


def describe(scope: str) -> str:
    item = SCOPE_CATALOG.get(scope)
    return item["description"] if item else scope


def scope_options(selected=()) -> list[dict]:
    chosen = set(selected or ())
    return [
        {
            "key": key,
            "label": label_for(key),
            "group": SCOPE_CATALOG[key]["group"],
            "description": describe(key),
            "checked": key in chosen,
        }
        for key in ALL_SCOPES
    ]
