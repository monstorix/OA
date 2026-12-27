"""外部模板的字段契约：页面字段表、示例值、令牌识别共用一处。

令牌按「公共 / 主数据源 / 关联数据」组织。主数据源保留原有短令牌；
同时提供 ``rd_*`` / ``df_*`` / ``doc_*`` 稳定前缀别名，模板不再与导出类型绑定。
关联数据令牌使用 ``i_doc_*`` / ``i_rd_*``，仍符合 ``{i_*`` 条目令牌规则。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from django.apps import apps
from django.core.exceptions import AppRegistryNotReady
from django.db import OperationalError, ProgrammingError


@dataclass(frozen=True)
class TemplateField:
    key: str
    label: str
    sample: str
    scope: str  # head / item / body


TOKEN_RE = re.compile(r"\{[A-Za-z0-9_]+\}")
TOKEN_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,29}$")

COMMON_HEADER = [
    TemplateField("sitename", "站点名", "融媒体稿件系统", "head"),
    TemplateField("generated_at", "生成时间", "2026-11-02 18:30", "head"),
]

RUNDOWN_HEADER = [
    COMMON_HEADER[0],
    TemplateField("date", "播出日期", "2026-11-02", "head"),
    TemplateField("weekday", "星期", "星期一", "head"),
    TemplateField("title", "单据标题", "今日要闻串联单", "head"),
    TemplateField("col", "栏目（未填则用整单栏目）", "今日要闻", "head"),
    TemplateField("totdur", "总时长", "12:30", "head"),
    TemplateField("count", "条目数", "8", "head"),
    TemplateField("creator", "制单人", "张三", "head"),
    COMMON_HEADER[1],
]

RUNDOWN_ITEM = [
    TemplateField("i_seq", "序号", "1", "item"),
    TemplateField("i_colname", "栏目", "今日要闻", "item"),
    TemplateField("i_columns", "栏目（兼容字段，与 i_colname 相同）", "今日要闻", "item"),
    TemplateField("i_title", "标题", "县城新区正式通车", "item"),
    TemplateField("i_reporter", "记者", "张三", "item"),
    TemplateField("i_duration", "时长", "1:20", "item"),
    TemplateField("i_source", "来源", "本台", "item"),
    TemplateField("i_remark", "备注", "—", "item"),
    TemplateField("i_docid", "关联稿件 id", "#1024", "item"),
    TemplateField("i_type", "条目类型", "系统稿件", "item"),
]

RUNDOWN_PREFIX = [
    TemplateField("rd_sitename", "站点名（串联单）", "融媒体稿件系统", "head"),
    TemplateField("rd_date", "播出日期（串联单）", "2026-11-02", "head"),
    TemplateField("rd_weekday", "星期（串联单）", "星期一", "head"),
    TemplateField("rd_title", "单据标题（串联单）", "今日要闻串联单", "head"),
    TemplateField("rd_col", "栏目（串联单）", "今日要闻", "head"),
    TemplateField("rd_colname", "栏目别名（串联单）", "今日要闻", "head"),
    TemplateField("rd_totdur", "总时长（串联单）", "12:30", "head"),
    TemplateField("rd_count", "条目数（串联单）", "8", "head"),
    TemplateField("rd_creator", "制单人（串联单）", "张三", "head"),
    TemplateField("rd_generated_at", "生成时间（串联单）", "2026-11-02 18:30", "head"),
]

RUNDOWN_DOC_HEADER = [
    TemplateField("doc_count", "关联稿件数", "2", "head"),
    TemplateField("doc_reporters", "关联稿件记者", "张三、李四", "head"),
    TemplateField("doc_tags", "关联稿件标签", "民生、时政", "head"),
]

RUNDOWN_DOC_ITEM = [
    TemplateField("i_doc_id", "关联稿件 id", "#1024", "item"),
    TemplateField("i_doc_title", "关联稿件标题", "县城新区正式通车", "item"),
    TemplateField("i_doc_reporter", "关联稿件记者", "张三", "item"),
    TemplateField("i_doc_gjdate", "关联稿件播出日期", "2026-11-02", "item"),
    TemplateField("i_doc_subdate", "关联稿件提交日期", "2026-11-02 17:20", "item"),
    TemplateField("i_doc_doctype", "关联稿件类型", "标准稿件", "item"),
    TemplateField("i_doc_type", "关联稿件平台类型", "标准", "item"),
    TemplateField("i_doc_tags", "关联稿件标签", "民生、时政", "item"),
    TemplateField("i_doc_status", "关联稿件审稿状态", "已通过", "item"),
]

DOCFORM_HEADER = [
    COMMON_HEADER[0],
    TemplateField("date", "生成日期", "2026-11-02", "head"),
    TemplateField("count", "稿件篇数", "2", "head"),
    TemplateField("tplname", "模板名称", "审播单", "head"),
    COMMON_HEADER[1],
]

DOCFORM_ITEM = [
    TemplateField("i_seq", "序号", "1", "item"),
    TemplateField("i_title", "标题（原样）", "县城新区正式通车", "item"),
    TemplateField("i_title_full", "带前缀标题", "【民生】县城新区正式通车", "item"),
    TemplateField("i_reporter", "记者", "张三", "item"),
    TemplateField("i_gjdate", "播出日期", "2026-11-02", "item"),
    TemplateField("i_doctype", "稿件类型", "标准稿件", "item"),
    TemplateField("i_type", "平台类型", "标准", "item"),
    TemplateField("i_tags", "标签", "民生、时政", "item"),
    TemplateField("i_status", "审稿状态", "已通过", "item"),
    TemplateField("i_docid", "稿件 id", "#1024", "item"),
    TemplateField("i_content", "正文（纯文本）", "县城新区今天正式通车。", "item"),
]

DOCFORM_PREFIX = [
    TemplateField("df_sitename", "站点名（稿件集合）", "融媒体稿件系统", "head"),
    TemplateField("df_date", "生成日期（稿件集合）", "2026-11-02", "head"),
    TemplateField("df_count", "稿件篇数（稿件集合）", "2", "head"),
    TemplateField("df_tplname", "模板名称（稿件集合）", "审播单", "head"),
    TemplateField("df_generated_at", "生成时间（稿件集合）", "2026-11-02 18:30", "head"),
]

DOCFORM_DOC_ITEM = [
    TemplateField("i_doc_id", "稿件 id（集合条目）", "#1024", "item"),
    TemplateField("i_doc_title", "稿件标题（集合条目）", "县城新区正式通车", "item"),
    TemplateField("i_doc_reporter", "稿件记者（集合条目）", "张三", "item"),
    TemplateField("i_doc_gjdate", "稿件播出日期（集合条目）", "2026-11-02", "item"),
    TemplateField("i_doc_doctype", "稿件类型（集合条目）", "标准稿件", "item"),
    TemplateField("i_doc_type", "稿件平台类型（集合条目）", "标准", "item"),
    TemplateField("i_doc_tags", "稿件标签（集合条目）", "民生、时政", "item"),
    TemplateField("i_doc_status", "稿件审稿状态（集合条目）", "已通过", "item"),
    TemplateField("i_doc_content", "稿件正文（集合条目）", "县城新区今天正式通车。", "item"),
]

DOC_HEADER = [
    COMMON_HEADER[0],
    TemplateField("title", "稿件标题", "县城新区正式通车", "head"),
    TemplateField("reporter", "记者（含合作）", "张三、李四", "head"),
    TemplateField("gjdate", "播出日期", "2026-11-09", "head"),
    TemplateField("subdate", "提交日期", "2026-11-09", "head"),
    TemplateField("doctype", "稿件类型", "标准稿件", "head"),
    TemplateField("type", "平台类型", "标准", "head"),
    TemplateField("tags", "标签", "民生、时政", "head"),
    TemplateField("status", "审稿状态", "已通过", "head"),
    TemplateField("docid", "稿件 id", "#1024", "head"),
    COMMON_HEADER[1],
    TemplateField("body", "正文（块级插入）", "县城新区今天正式通车……", "body"),
]

DOC_PREFIX = [
    TemplateField("doc_sitename", "站点名（稿件）", "融媒体稿件系统", "head"),
    TemplateField("doc_title", "稿件标题（稿件）", "县城新区正式通车", "head"),
    TemplateField("doc_reporter", "记者（稿件）", "张三、李四", "head"),
    TemplateField("doc_gjdate", "播出日期（稿件）", "2026-11-09", "head"),
    TemplateField("doc_date", "播出日期别名（稿件）", "2026-11-09", "head"),
    TemplateField("doc_subdate", "提交日期（稿件）", "2026-11-09", "head"),
    TemplateField("doc_doctype", "稿件类型（稿件）", "标准稿件", "head"),
    TemplateField("doc_type", "平台类型（稿件）", "标准", "head"),
    TemplateField("doc_tags", "标签（稿件）", "民生、时政", "head"),
    TemplateField("doc_status", "审稿状态（稿件）", "已通过", "head"),
    TemplateField("doc_id", "稿件 id（稿件）", "#1024", "head"),
    TemplateField("doc_generated_at", "生成时间（稿件）", "2026-11-09 18:30", "head"),
]

DOC_RD_HEADER = [
    TemplateField("rd_count", "所在串联单数", "2", "head"),
    TemplateField("rd_titles", "所在串联单标题", "今日要闻串联单、晚间新闻", "head"),
    TemplateField("rd_dates", "所在串联单日期", "2026-11-02、2026-11-03", "head"),
]

DOC_RD_ITEM = [
    TemplateField("i_rd_id", "串联单 id", "#88", "item"),
    TemplateField("i_rd_date", "串联单播出日期", "2026-11-02", "item"),
    TemplateField("i_rd_weekday", "串联单星期", "星期一", "item"),
    TemplateField("i_rd_title", "串联单标题", "今日要闻串联单", "item"),
    TemplateField("i_rd_col", "串联单栏目", "今日要闻", "item"),
    TemplateField("i_rd_item_seq", "所在条目序号", "3", "item"),
    TemplateField("i_rd_item_title", "所在条目标题", "县城新区正式通车", "item"),
    TemplateField("i_rd_item_reporter", "所在条目记者", "张三", "item"),
    TemplateField("i_rd_item_duration", "所在条目时长", "1:20", "item"),
]

FIELDS = {
    "rundown": {"head": RUNDOWN_HEADER, "item": RUNDOWN_ITEM},
    "docform": {"head": DOCFORM_HEADER, "item": DOCFORM_ITEM},
    "doc": {"head": DOC_HEADER, "item": []},
}

PREFIX_FIELDS = {
    "rundown": RUNDOWN_PREFIX,
    "docform": DOCFORM_PREFIX,
    "doc": DOC_PREFIX,
}

RELATED_FIELDS = {
    "rundown": (RUNDOWN_DOC_HEADER, RUNDOWN_DOC_ITEM),
    "docform": ([], DOCFORM_DOC_ITEM),
    "doc": (DOC_RD_HEADER, DOC_RD_ITEM),
}

# 兼容旧模板：这些别名不单独展示，但替换与校验时视为已知令牌。
ALIASES = {
    "rundown": {"colname": "col"},
    "docform": {},
    "doc": {"date": "gjdate"},
}

DOC_BODY_SAMPLE = (
    "<p>县城新区今天正式通车，群众出行更加便利。</p>"
    "<p>下一步，将持续完善配套服务。</p>"
)


def fields(kind: str) -> list[TemplateField]:
    """主数据源的原始字段契约（保持旧行为）。"""
    data = FIELDS.get(kind, FIELDS["rundown"])
    return [*data["head"], *data["item"]]


def applicable_fields(kind: str) -> list[TemplateField]:
    """当前单据实际可填充的全部字段：主数据源 + 前缀别名 + 关联数据。"""
    data = FIELDS.get(kind, FIELDS["rundown"])
    related_head, related_item = RELATED_FIELDS.get(kind, ([], []))
    return [
        *data["head"],
        *data["item"],
        *PREFIX_FIELDS.get(kind, []),
        *related_head,
        *related_item,
    ]


def source_only(kind: str) -> list[TemplateField]:
    """主数据源字段去掉公共字段，供令牌手册分组展示。"""
    common = {field.key for field in COMMON_HEADER}
    return [field for field in fields(kind) if field.key not in common]


def catalog() -> list[dict]:
    """全部数据类型的令牌目录，供令牌手册与类型详情页使用。"""
    return [
        {"key": "common", "label": "公共令牌", "applies_to": ("rundown", "docform", "doc"),
         "fields": list(COMMON_HEADER)},
        {"key": "rundown", "label": "串联单", "applies_to": ("rundown",),
         "fields": [*source_only("rundown"), *RUNDOWN_PREFIX]},
        {"key": "rundown_doc", "label": "串联单关联稿件", "applies_to": ("rundown",),
         "fields": [*RUNDOWN_DOC_HEADER, *RUNDOWN_DOC_ITEM]},
        {"key": "docform", "label": "稿件集合", "applies_to": ("docform",),
         "fields": [*source_only("docform"), *DOCFORM_PREFIX]},
        {"key": "docform_doc", "label": "稿件集合条目稿件", "applies_to": ("docform",),
         "fields": list(DOCFORM_DOC_ITEM)},
        {"key": "doc", "label": "单篇稿件", "applies_to": ("doc",),
         "fields": [*source_only("doc"), *DOC_PREFIX]},
        {"key": "doc_rundown", "label": "稿件关联串联单", "applies_to": ("doc",),
         "fields": [*DOC_RD_HEADER, *DOC_RD_ITEM]},
    ]


def alias_tokens(kind: str) -> list[dict]:
    return [
        {"token": "{" + alias + "}", "target": "{" + target + "}"}
        for alias, target in ALIASES.get(kind, {}).items()
    ]


def reserved_keys() -> set[str]:
    keys = {"body"}
    for data in FIELDS.values():
        keys.update(field.key for field in data["head"])
        keys.update(field.key for field in data["item"])
    for items in PREFIX_FIELDS.values():
        keys.update(field.key for field in items)
    for items in RELATED_FIELDS.values():
        keys.update(field.key for group in items for field in group)
    for aliases in ALIASES.values():
        keys.update(aliases)
    return keys


_DB_ERRORS = (ImportError, AppRegistryNotReady, OperationalError, ProgrammingError, RuntimeError)


def static_token_rows() -> list[dict]:
    """读取全局静态令牌；未迁移、表不可用或测试禁库时回退空。"""
    try:
        from core.models import StaticToken

        return [
            {
                "id": row.id, "key": row.key, "label": row.label,
                "value": row.value, "enabled": row.enabled, "sortno": row.sortno,
            }
            for row in StaticToken.objects.all().order_by("sortno", "key")
        ]
    except _DB_ERRORS:  # pragma: no cover - 由环境决定
        return []


def static_token_values() -> dict[str, str]:
    reserved = reserved_keys()
    values = {}
    for row in static_token_rows():
        key = str(row.get("key") or "")
        if not row.get("enabled") or key in reserved or key.startswith("i_"):
            continue
        if not TOKEN_KEY_RE.match(key):
            continue
        values["{" + key + "}"] = str(row.get("value") or "")
    return values


def merged_header(header: dict[str, str] | None) -> dict[str, str]:
    """静态令牌只补位；业务/内置令牌优先，避免静态值覆盖真实数据。"""
    values = static_token_values()
    values.update({key: value for key, value in (header or {}).items() if value is not None})
    return values


def known_tokens(kind: str) -> set[str]:
    tokens = {"{" + field.key + "}" for field in applicable_fields(kind)}
    for alias in ALIASES.get(kind, {}):
        tokens.add("{" + alias + "}")
    tokens |= set(static_token_values())
    return tokens


def sample_header(kind: str) -> dict[str, str]:
    values = {
        field.key: field.sample
        for field in applicable_fields(kind)
        if field.scope == "head"
    }
    return {"{" + key + "}": value for key, value in values.items()}


def sample_body(kind: str) -> str | None:
    """稿件模板的试填正文；其他单据没有块级正文。"""
    return DOC_BODY_SAMPLE if kind == "doc" else None


def sample_items(kind: str) -> list[dict[str, str]]:
    data = FIELDS.get(kind, FIELDS["rundown"])
    item_fields = [field for field in applicable_fields(kind) if field.scope == "item"]
    if kind == "docform":
        rows = [
            {"i_title": "县城新区正式通车", "i_title_full": "【民生】县城新区正式通车",
             "i_reporter": "张三", "i_tags": "民生、时政", "i_status": "已通过",
             "i_content": "县城新区今天正式通车，群众出行更加便利。",
             "i_doc_title": "县城新区正式通车", "i_doc_reporter": "张三",
             "i_doc_tags": "民生、时政", "i_doc_status": "已通过",
             "i_doc_content": "县城新区今天正式通车，群众出行更加便利。"},
            {"i_title": "冬修水利全面展开", "i_title_full": "【时政】冬修水利全面展开",
             "i_reporter": "李四", "i_tags": "时政", "i_status": "未审",
             "i_content": "全县冬修水利工程已全面展开。",
             "i_doc_title": "冬修水利全面展开", "i_doc_reporter": "李四",
             "i_doc_tags": "时政", "i_doc_status": "未审",
             "i_doc_content": "全县冬修水利工程已全面展开。"},
        ]
    elif kind == "doc":
        rows = [
            {"i_rd_title": "今日要闻串联单", "i_rd_col": "今日要闻",
             "i_rd_item_title": "县城新区正式通车", "i_rd_item_reporter": "张三",
             "i_rd_item_duration": "1:20"},
        ]
    else:
        rows = [
            {"i_title": "县城新区正式通车", "i_reporter": "张三", "i_source": "本台",
             "i_remark": "头条", "i_doc_title": "县城新区正式通车",
             "i_doc_reporter": "张三", "i_doc_tags": "民生、时政"},
            {"i_title": "冬修水利全面展开", "i_reporter": "李四", "i_source": "本台",
             "i_remark": "", "i_doc_title": "冬修水利全面展开",
             "i_doc_reporter": "李四", "i_doc_tags": "时政"},
        ]
    result = []
    for seq, row in enumerate(rows, start=1):
        values = {field.key: field.sample for field in item_fields}
        values.update(row)
        if kind != "doc":
            values["i_seq"] = str(seq)
        result.append({"{" + key + "}": value for key, value in values.items()})
    return result


def scan_tokens(text: str) -> set[str]:
    return set(TOKEN_RE.findall(text or ""))


def unknown_tokens(kind: str, tokens: set[str]) -> list[str]:
    known = known_tokens(kind)
    return sorted(token for token in tokens if token not in known)
