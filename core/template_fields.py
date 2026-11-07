"""外部模板的字段契约：页面字段表、示例值、令牌识别共用一处。"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class TemplateField:
    key: str
    label: str
    sample: str
    scope: str  # head / item


TOKEN_RE = re.compile(r"\{[A-Za-z0-9_]+\}")

RUNDOWN_HEADER = [
    TemplateField("sitename", "站点名", "那坡融媒稿件系统", "head"),
    TemplateField("date", "播出日期", "2026-11-02", "head"),
    TemplateField("weekday", "星期", "星期一", "head"),
    TemplateField("title", "单据标题", "今日要闻串联单", "head"),
    TemplateField("col", "栏目（未填则用整单栏目）", "今日要闻", "head"),
    TemplateField("totdur", "总时长", "12:30", "head"),
    TemplateField("count", "条目数", "8", "head"),
    TemplateField("creator", "制单人", "张三", "head"),
    TemplateField("generated_at", "生成时间", "2026-11-02 18:30", "head"),
]

RUNDOWN_ITEM = [
    TemplateField("i_seq", "序号", "1", "item"),
    TemplateField("i_colname", "条目栏目", "今日要闻", "item"),
    TemplateField("i_title", "标题", "县城新区正式通车", "item"),
    TemplateField("i_reporter", "记者", "张三", "item"),
    TemplateField("i_duration", "时长", "1:20", "item"),
    TemplateField("i_source", "来源", "本台", "item"),
    TemplateField("i_remark", "备注", "—", "item"),
    TemplateField("i_docid", "关联稿件 id", "#1024", "item"),
    TemplateField("i_type", "条目类型", "系统稿件", "item"),
]

DOCFORM_HEADER = [
    TemplateField("sitename", "站点名", "那坡融媒稿件系统", "head"),
    TemplateField("date", "生成日期", "2026-11-02", "head"),
    TemplateField("count", "稿件篇数", "2", "head"),
    TemplateField("tplname", "模板名称", "审播单", "head"),
    TemplateField("generated_at", "生成时间", "2026-11-02 18:30", "head"),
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

FIELDS = {
    "rundown": {"head": RUNDOWN_HEADER, "item": RUNDOWN_ITEM},
    "docform": {"head": DOCFORM_HEADER, "item": DOCFORM_ITEM},
}

# 兼容旧模板：这些别名不单独展示，但替换与校验时视为已知令牌。
ALIASES = {
    "rundown": {"colname": "col"},
    "docform": {},
}


def fields(kind: str) -> list[TemplateField]:
    data = FIELDS.get(kind, FIELDS["rundown"])
    return [*data["head"], *data["item"]]


def known_tokens(kind: str) -> set[str]:
    tokens = {"{" + field.key + "}" for field in fields(kind)}
    for alias in ALIASES.get(kind, {}):
        tokens.add("{" + alias + "}")
    return tokens


def sample_header(kind: str) -> dict[str, str]:
    values = {
        field.key: field.sample
        for field in FIELDS.get(kind, FIELDS["rundown"])["head"]
    }
    return {"{" + key + "}": value for key, value in values.items()}


def sample_items(kind: str) -> list[dict[str, str]]:
    data = FIELDS.get(kind, FIELDS["rundown"])["item"]
    if kind == "docform":
        rows = [
            {"i_title": "县城新区正式通车", "i_title_full": "【民生】县城新区正式通车",
             "i_reporter": "张三", "i_tags": "民生、时政", "i_status": "已通过",
             "i_content": "县城新区今天正式通车，群众出行更加便利。"},
            {"i_title": "冬修水利全面展开", "i_title_full": "【时政】冬修水利全面展开",
             "i_reporter": "李四", "i_tags": "时政", "i_status": "未审",
             "i_content": "全县冬修水利工程已全面展开。"},
        ]
    else:
        rows = [
            {"i_title": "县城新区正式通车", "i_reporter": "张三", "i_source": "本台",
             "i_remark": "头条"},
            {"i_title": "冬修水利全面展开", "i_reporter": "李四", "i_source": "本台",
             "i_remark": ""},
        ]
    result = []
    for seq, row in enumerate(rows, start=1):
        values = {field.key: field.sample for field in data}
        values.update(row)
        values["i_seq"] = str(seq)
        result.append({"{" + key + "}": value for key, value in values.items()})
    return result


def scan_tokens(text: str) -> set[str]:
    return set(TOKEN_RE.findall(text or ""))


def unknown_tokens(kind: str, tokens: set[str]) -> list[str]:
    known = known_tokens(kind)
    return sorted(token for token in tokens if token not in known)
