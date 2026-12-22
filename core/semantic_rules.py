"""可插拔的稿件语义规则：段首标签、署名与正文标题过滤。

规则全部来自 `config/semantic_rules.toml`（可用 `OA_SEMANTIC_RULES` 指向其他
文件），代码只负责加载、校验和执行。这样生产上遇到新的同期声/现场声写法时，
改配置即可，不必改 Python 或用脚本回填。

文件按 mtime 缓存；修改配置后下一次请求自动重载，不需要重启 Apache。
"""

from __future__ import annotations

import html as html_lib
import logging
import os
import re
import tomllib
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from django.core.cache import cache

logger = logging.getLogger("oa.semantic")

DEFAULT_RULES_PATH = Path(__file__).resolve().parent.parent / "config" / "semantic_rules.toml"

KIND_NORMAL = "normal"
KIND_SYNC = "sync"
KIND_SCENE = "scene"

ROLE_BODY = "body"
ROLE_LEAD = "lead"
ROLE_SYNC = "sync"
ROLE_SCENE = "scene"
ROLE_SIGNATURE = "signature"

_ALLOWED_KINDS = {KIND_NORMAL, KIND_SYNC, KIND_SCENE}
_ALLOWED_ROLES = {ROLE_BODY, ROLE_LEAD, ROLE_SYNC, ROLE_SCENE, ROLE_SIGNATURE}


@dataclass(frozen=True)
class LabelRule:
    name: str
    kind: str
    role: str
    patterns: tuple[re.Pattern, ...]

    @property
    def keyword(self) -> str:
        """用于主题分块样式的关键词；去掉规则名中的括注。"""
        return re.split(r"[（(]", self.name, maxsplit=1)[0].strip()


@dataclass(frozen=True)
class TitleRule:
    enabled: bool
    max_leading_blocks: int
    tokens: tuple[str, ...]
    strip_prefixes: tuple[re.Pattern, ...]
    normalize_whitespace: bool
    casefold: bool


@dataclass(frozen=True)
class SignatureRule:
    enabled: bool
    max_chars: int
    forbid_terminal_punctuation: bool
    patterns: tuple[re.Pattern, ...]


@dataclass(frozen=True)
class Rules:
    labels: tuple[LabelRule, ...]
    title: TitleRule
    signature: SignatureRule


_CACHE_PREFIX = "semantic_rules:"
_CACHE_TIMEOUT = 300


def rules_path() -> Path:
    """规则文件路径；环境变量优先，便于不同站点挂不同规则。"""
    configured = (os.environ.get("OA_SEMANTIC_RULES") or "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_RULES_PATH


def _compile_many(items, *, source: str) -> tuple[re.Pattern, ...]:
    patterns = []
    for item in items or []:
        text = str(item or "").strip()
        if not text:
            continue
        try:
            patterns.append(re.compile(text))
        except re.error as exc:
            logger.warning("语义规则正则无效（%s）：%r（%s）", source, text, exc)
    return tuple(patterns)


def _empty_rules() -> Rules:
    return Rules(
        labels=(),
        title=TitleRule(False, 1, (), (), True, True),
        signature=SignatureRule(False, 80, True, ()),
    )


def load_rules() -> Rules:
    """加载并缓存规则；文件缺失/损坏时停用规则而不是让站点 500。"""
    path = rules_path()
    try:
        stat = path.stat()
    except OSError as exc:
        logger.warning("语义规则文件不可读：%s（%s）；已停用语义规则", path, exc)
        return _empty_rules()

    key = "%s%s:%d:%d" % (_CACHE_PREFIX, path, stat.st_mtime_ns, stat.st_size)
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logger.warning("语义规则文件解析失败：%s（%s）；已停用语义规则", path, exc)
        return _empty_rules()

    title_raw = raw.get("title") or {}
    title_prefixes = _compile_many(
        title_raw.get("strip_prefixes"), source="title.strip_prefixes")
    title_tokens = tuple(str(item) for item in (title_raw.get("tokens") or []) if item)
    try:
        max_leading = max(1, int(title_raw.get("max_leading_blocks", 1)))
    except (TypeError, ValueError):
        max_leading = 1
    title = TitleRule(
        enabled=bool(title_raw.get("enabled", True)),
        max_leading_blocks=max_leading,
        tokens=title_tokens,
        strip_prefixes=title_prefixes,
        normalize_whitespace=bool(title_raw.get("normalize_whitespace", True)),
        casefold=bool(title_raw.get("casefold", True)),
    )

    signature_raw = raw.get("signature") or {}
    try:
        signature_max = max(1, int(signature_raw.get("max_chars", 80)))
    except (TypeError, ValueError):
        signature_max = 80
    signature = SignatureRule(
        enabled=bool(signature_raw.get("enabled", True)),
        max_chars=signature_max,
        forbid_terminal_punctuation=bool(
            signature_raw.get("forbid_terminal_punctuation", True)),
        patterns=_compile_many(
            signature_raw.get("patterns"), source="signature.patterns"),
    )

    labels: list[LabelRule] = []
    for index, item in enumerate(raw.get("labels") or [], start=1):
        if not isinstance(item, dict):
            logger.warning("语义规则 labels[%d] 不是表，已忽略", index)
            continue
        name = str(item.get("name") or "规则%d" % index).strip()
        kind = str(item.get("kind") or KIND_NORMAL).strip()
        role = str(item.get("role") or ROLE_BODY).strip()
        if kind not in _ALLOWED_KINDS or role not in _ALLOWED_ROLES:
            logger.warning(
                "语义规则 %s 的 kind/role 无效：%s/%s，已忽略", name, kind, role)
            continue
        patterns = _compile_many(item.get("patterns"), source="labels.%s" % name)
        if patterns:
            labels.append(LabelRule(name, kind, role, patterns))

    loaded = Rules(labels=tuple(labels), title=title, signature=signature)
    cache.set(key, loaded, _CACHE_TIMEOUT)
    logger.info(
        "语义规则已加载：%s（labels=%d，title=%s，signature=%s）",
        path, len(labels), title.enabled, signature.enabled)
    return loaded


def _match_label(text: str):
    stripped = (text or "").lstrip()
    if not stripped:
        return None, ""
    for rule in load_rules().labels:
        for pattern in rule.patterns:
            match = pattern.match(stripped)
            if match:
                return rule, match.group(0)
    return None, ""


def classify_text(text: str) -> tuple[str, str, str]:
    """返回 `(kind, role, marker)`；没有命中维护规则时回退正文。"""
    rule, marker = _match_label(text)
    if rule is None:
        return KIND_NORMAL, ROLE_BODY, ""
    return rule.kind, rule.role, marker


def label_keywords() -> tuple[str, ...]:
    """配置中可用的标记关键词（按配置顺序去重）。"""
    seen: list[str] = []
    for rule in load_rules().labels:
        keyword = rule.keyword
        if keyword and keyword not in seen:
            seen.append(keyword)
    return tuple(seen)


def label_keyword(text: str) -> str:
    """返回命中的标记关键词；未命中返回空字符串。"""
    rule, _marker = _match_label(text)
    return rule.keyword if rule is not None else ""


def role_for_keyword(keyword: str) -> str:
    """标记关键词对应的段落角色；自定义关键词回退正文。"""
    keyword = (keyword or "").strip()
    if not keyword:
        return ROLE_BODY
    for rule in load_rules().labels:
        if rule.keyword == keyword:
            return rule.role
    return ROLE_BODY


def has_kind(text: str, kind: str) -> bool:
    return classify_text(text)[0] == kind


def is_signature(text: str) -> bool:
    rule = load_rules().signature
    if not rule.enabled:
        return False
    text = (text or "").strip()
    if not text or len(text) > rule.max_chars:
        return False
    if rule.forbid_terminal_punctuation and text[-1] in "。！？!?":
        return False
    return any(pattern.match(text) for pattern in rule.patterns)


def _strip_title_prefix(text: str, rule: TitleRule) -> str:
    value = (text or "").lstrip()
    for pattern in rule.strip_prefixes:
        value = pattern.sub("", value, count=1)
    return value


def _normalize_title_text(text: str, rule: TitleRule) -> str:
    value = unicodedata.normalize("NFKC", text or "")
    if rule.normalize_whitespace:
        value = re.sub(r"[\s\u3000]+", " ", value).strip()
    if rule.casefold:
        value = value.casefold()
    return value


def title_line_matches(text: str, title: str) -> bool:
    """标题行是否等于稿件标题；默认容忍【标题】前缀、全角空格与大小写。"""
    rule = load_rules().title
    if not rule.enabled or not (title or "").strip():
        return False
    line = _strip_title_prefix(text, rule)
    expected = _strip_title_prefix(title, rule)
    line = _normalize_title_text(line, rule)
    expected = _normalize_title_text(expected, rule)
    return bool(line and expected and line == expected)


_GENERIC_MARKER_PREFIX_RE = re.compile(
    r"^\s*(?:【[^】]{1,20}】|［[^］]{1,20}］|\[[^\]]{1,20}\]|"
    r"（[^）]{1,20}）|\([^)]{1,20}\))\s*"
)


def title_block_matches(text: str, title: str | None) -> bool:
    """整块文本是否就是稿件标题，容忍标题前缀与通用括号标记前缀。

    用于清理历史稿件中与元数据标题重复的块；只比较整块文本，不修改
    正文句子内部的同名片段，也不删除标题不作为整块内容出现的段落。
    """
    rule = load_rules().title
    if not rule.enabled or not (title or "").strip():
        return False
    if title_line_matches(text, title):
        return True
    stripped = _GENERIC_MARKER_PREFIX_RE.sub("", text or "", count=1)
    return title_line_matches(stripped, title)


def strip_leading_title_lines(lines: Iterable[str], title: str | None) -> list[str]:
    """去掉正文开头最多 N 个非空块中的标题行；不碰正文后面的同名句子。"""
    values = list(lines)
    rule = load_rules().title
    if not rule.enabled or not (title or "").strip():
        return values
    checked = 0
    for index, line in enumerate(values):
        if not (line or "").strip():
            continue
        checked += 1
        if checked > rule.max_leading_blocks:
            break
        if title_line_matches(line, title):
            return values[:index] + values[index + 1:]
    return values


def strip_leading_title_blocks(
    blocks: Iterable[dict],
    title: str | None,
    text_of: Callable[[dict], str],
) -> list[dict]:
    """块级版本，供 DOCX 解析结果过滤标题段。"""
    values = list(blocks)
    rule = load_rules().title
    if not rule.enabled or not (title or "").strip():
        return values
    checked = 0
    for index, block in enumerate(values):
        text = text_of(block) or ""
        if not text.strip():
            continue
        checked += 1
        if checked > rule.max_leading_blocks:
            break
        if title_line_matches(text, title):
            return values[:index] + values[index + 1:]
    return values


_TAG_RE = re.compile(r"<[^>]+>", re.S)
_LEADING_BLOCK_RE = re.compile(
    r"\s*<(?P<tag>p|div|h[1-6]|li)\b[^>]*>(?P<inner>.*?)</(?P=tag)\s*>",
    re.I | re.S,
)


def _html_text(fragment: str) -> str:
    return html_lib.unescape(_TAG_RE.sub(" ", fragment or ""))


def strip_leading_title_html(html: str, title: str | None) -> str:
    """从正文 HTML 开头移除标题块。

    只处理开头连续的 p/div/h1-h6/li；遇到第一个非空且不匹配标题的块即停止。
    这不是通用 DOM 重写器，但覆盖 WangEditor 的正常段落结构，且不触碰正文后面的
    同名句子。标题块可能带 strong/span 等行内标签，按文本比较。
    """
    raw = html or ""
    rule = load_rules().title
    if not rule.enabled or not (title or "").strip():
        return raw
    pos = 0
    checked = 0
    while True:
        match = _LEADING_BLOCK_RE.match(raw, pos)
        if not match:
            break
        inner = match.group("inner")
        if not _html_text(inner).strip():
            pos = match.end()
            continue
        checked += 1
        if checked > rule.max_leading_blocks:
            break
        if title_line_matches(_html_text(inner), title):
            return raw[:match.start()] + raw[match.end():]
        break
    return raw


def strip_leading_title_plain(text: str, title: str | None) -> str:
    """纯文本版本：去掉标题行并清理因此留下的开头空行。"""
    lines = strip_leading_title_lines((text or "").split("\n"), title)
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines)
