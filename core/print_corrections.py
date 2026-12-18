"""打印校订：只覆盖本次输出的单据文字，不写回任何业务数据。

设计约束（对应旧“打印页就地编辑”被拆除的原因）：

- 校订值不落库、不占会话：压缩后随 URL 传给 PDF 承载页，跨
  “承载页 → ?raw=1 取 PDF” 两次请求仍然有效，也天然支持多进程部署；
- 服务端只接受白名单字段与长度上限，未知 id / 字段一律丢弃；
- 值最终作为模板文本插入（DOCX 的 run.text / XLSX 单元格），不参与
  HTML 或模板语法解析，因此不存在注入到页面或模板执行的问题；
- 载荷有上限，超出时明确报错，避免贴近网关的请求头长度限制。

载荷结构::

    {"v": 1,
     "d": {"<doc_id>": {"title": "...", ...}},        # 稿件集合（审播单）
     "h": {"title": "...", "colname": "..."},          # 串联单抬头
     "i": {"<item_id>": {"title": "...", ...}}}        # 串联单条目
"""

from __future__ import annotations

import base64
import json
import re
import zlib

VERSION = 1

# 编码后（URL 参数）与解压后的最大长度。校订只针对零星错误，超出即提示分批。
MAX_ENCODED = 6000
MAX_DECOMPRESSED = 32768
MAX_VALUE = 500

# 与 docform_output._docform_items / rd_output.rundown_docx_bytes 的取值字段
# 一一对应；新增可校订字段时两边同步，避免出现“输入了却打不出来”。
DOCFORM_FIELDS = {
    "title": 300,
    "reporter": 200,
    "gjdate": 20,
    "status": 8,
    "platform": 8,
    "tags": 300,
}
RUNDOWN_HEAD_FIELDS = {"title": 100, "colname": 50}
RUNDOWN_ITEM_FIELDS = {
    "colname": 50,
    "title": 200,
    "reporter": 100,
    "duration": 20,
    "source": 100,
    "remark": 255,
}

# 枚举字段只接受固定值；其余字段按文本处理。平台取值由调用方按当前平台表传入，
# 缺省时只允许内置平台编码。
DOCFORM_ENUMS = {
    "status": {"0", "1", "2"},
}
DEFAULT_PLATFORM_VALUES = {"standard", "newmedia"}

# C0/DEL + 孤立代理项 + U+FFFE/U+FFFF：这些字符不能被 lxml 写入 XML
# （与 core/output/xml_text.py 同口径，这里是进入覆盖层的第一道过滤）
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff\ufffe\uffff]")


class PayloadError(ValueError):
    """校订参数不可用（损坏、超长或不是约定结构）。"""


def clean_value(raw, limit: int = MAX_VALUE) -> str:
    """单行文本归一：去掉控制字符、压缩空白并截断。

    校订字段都是单据里的一行文字（标题/记者/时长/备注等），换行与制表符
    会把模板版式打乱，因此统一折成空格。
    """
    text = _CONTROL_RE.sub(" ", str(raw or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def encode(payload: dict) -> str:
    """把校订载荷压成 URL 安全的短串。"""
    if not isinstance(payload, dict) or not payload:
        raise PayloadError("没有可用的校订内容")
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    token = base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode("ascii").rstrip("=")
    if len(token) > MAX_ENCODED:
        raise PayloadError("校订内容过多，请分批打印")
    return token


def decode(token: str) -> dict:
    """还原校订载荷；结构不合法时抛 PayloadError。"""
    text = (token or "").strip()
    if not text:
        return {}
    if len(text) > MAX_ENCODED:
        raise PayloadError("校订参数过长，请重新校订")
    try:
        packed = base64.urlsafe_b64decode((text + "=" * (-len(text) % 4)).encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise PayloadError("校订参数无效，请重新校订") from exc
    try:
        unpacker = zlib.decompressobj()
        raw = unpacker.decompress(packed, MAX_DECOMPRESSED + 1)
        if len(raw) > MAX_DECOMPRESSED or unpacker.unconsumed_tail:
            raise PayloadError("校订参数过大，请重新校订")
    except zlib.error as exc:
        raise PayloadError("校订参数无效，请重新校订") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PayloadError("校订参数无效，请重新校订") from exc
    if not isinstance(payload, dict):
        raise PayloadError("校订参数结构不正确")
    return payload


def _clean_fields(raw, fields: dict[str, int],
                  enums: dict[str, set[str]] | None = None) -> dict[str, str]:
    """按字段白名单清洗一个映射；非字符串值按文本处理。"""
    if not isinstance(raw, dict):
        return {}
    result: dict[str, str] = {}
    for field, limit in fields.items():
        if field not in raw:
            continue
        value = clean_value(raw.get(field), limit)
        allowed = (enums or {}).get(field)
        if allowed is not None and value not in allowed:
            continue
        result[field] = value
    return result


def docform_overrides(payload: dict, valid_ids,
                      platform_values=None) -> dict[str, dict[str, str]]:
    """提取稿件集合校订：只保留本次请求的稿件 id 与白名单字段。"""
    raw = payload.get("d") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        return {}
    allowed = {str(value) for value in valid_ids}
    enums = dict(DOCFORM_ENUMS)
    enums["platform"] = (
        set(platform_values) if platform_values is not None
        else set(DEFAULT_PLATFORM_VALUES)
    )
    result: dict[str, dict[str, str]] = {}
    for doc_id, fields in raw.items():
        key = str(doc_id)
        if key not in allowed:
            continue
        cleaned = _clean_fields(fields, DOCFORM_FIELDS, enums)
        if cleaned:
            result[key] = cleaned
    return result


def rundown_overrides(payload: dict, valid_item_ids) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """提取串联单校订：(抬头字段, 条目字段)。"""
    if not isinstance(payload, dict):
        return {}, {}
    head = _clean_fields(payload.get("h"), RUNDOWN_HEAD_FIELDS)
    raw_items = payload.get("i")
    result: dict[str, dict[str, str]] = {}
    if isinstance(raw_items, dict):
        allowed = {str(value) for value in valid_item_ids}
        for item_id, fields in raw_items.items():
            key = str(item_id)
            if key not in allowed:
                continue
            cleaned = _clean_fields(fields, RUNDOWN_ITEM_FIELDS)
            if cleaned:
                result[key] = cleaned
    return head, result
