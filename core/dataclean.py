"""稿件二次清洗：扫描（只读）与 A/B 级清理。

背景：旧系统把 Access 二进制 blob 还原成文档再转 HTML，个别稿件残留乱码、
控制字符或转换失败的工具痕迹。扫描层只做「发现问题」——按规则打分并给出片段，
不修改任何数据；清理层 `clean_text` 只删除**有确定结论**的字符/片段，C 级
（U+FFFD、PUA、连续问号、转换工具词）永远只标记，交由人工在编辑页处理。

入口：`manage.py docclean scan` / `docclean apply` / `docclean rollback`。

判定原则：宁可漏报也不误报。所有规则只命中明确的异常字符或已知转换产物，
不按「像乱码的概率」猜；分数只用于排序，是否处理由人工逐批决定。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

# 每条规则：代码、说明、权重、正则（作用于原文或纯文本）
# 权重故意给得高，让「单个异常字符」也能越过默认阈值 10。
RULES: tuple[tuple[str, str, int, re.Pattern], ...] = (
    ("replacement_char", "Unicode 替换符（解码失败）", 40, re.compile("\ufffd")),
    ("nul_or_escape", "NUL 或转义后的空字符", 50, re.compile(r"\x00|\\x00|\\u0000")),
    ("control_char", "不可打印控制字符", 20,
     re.compile(r"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f]")),
    ("private_use", "私有区字符（字体/转换残留）", 25, re.compile(r"[\ue000-\uf8ff]")),
    ("mojibake", "UTF-8/GBK 双重编码残留", 15, re.compile(
        "\u00c3[\u00a0-\u00bf]|\u00c2[\u00a0-\u00bf]|\u00e2\u20ac|"
        "\u00ef\u00bf\u00bd|\u951f\u65a4\u62f7|\u70eb\u70eb\u70eb")),
    ("question_run", "连续问号（常见乱码占位）", 5, re.compile(r"\?{3,}")),
    ("html_residue", "未清掉的标签/注释", 10, re.compile(
        r"<o:p>|<w:|<!\[CDATA|<!--|\{HYPERLINK|<style", re.IGNORECASE)),
    ("convert_artifact", "文档转换工具痕迹", 10, re.compile(
        r"Microsoft\s+(?:Word|Office)|Normal\.dot|DataSource|PK\x03\x04", re.IGNORECASE)),
    # docx（ZIP）目录残片：旧转换把二进制尾部当正文写入，出现成片的
    # `word/*.xml`、`docProps/*`、`*.rels`、`[Content_Types].xml`。只报告不清理：
    # 残片边界无法可靠判定，自动截断有删正文风险，由人工在编辑页删除。
    ("docx_zip_residue", "docx ZIP 目录残片（需人工清理）", 30, re.compile(
        r"(?:word|docProps|customXml)/[A-Za-z0-9_.\-/]+\.(?:xml|rels)"
        r"|[A-Za-z0-9_.\-/]+\.rels"
        r"|\[Content_Types\]\.xml",
        re.IGNORECASE)),
)

MAX_SAMPLES = 3
SAMPLE_RADIUS = 24


@dataclass(frozen=True)
class Hit:
    code: str
    label: str
    count: int
    sample: str


def _sample(text: str, match: re.Match) -> str:
    start = max(0, match.start() - SAMPLE_RADIUS)
    end = min(len(text), match.end() + SAMPLE_RADIUS)
    fragment = text[start:end].replace("\n", " ").replace("\r", " ")
    return ("…" if start else "") + fragment.strip() + ("…" if end < len(text) else "")


def analyze_text(text: str) -> tuple[float, list[Hit]]:
    """对一段文本打分。返回 (score, hits)；score ∈ [0, 100]。"""
    if not text:
        return 0.0, []
    hits: list[Hit] = []
    score = 0
    for code, label, weight, pattern in RULES:
        matches = list(pattern.finditer(text))
        if not matches:
            continue
        hits.append(Hit(code, label, len(matches), _sample(text, matches[0])))
        score += weight
    return float(min(score, 100)), hits


def analyze_doc(content: str | None, plain: str | None) -> tuple[float, list[Hit]]:
    """正文 HTML 与纯文本分别扫描后合并（同一规则取较大计数，分数按命中规则合计）。"""
    merged: dict[str, Hit] = {}
    for text in (content or "", plain or ""):
        _, hits = analyze_text(text)
        for hit in hits:
            old = merged.get(hit.code)
            if old is None or hit.count > old.count:
                merged[hit.code] = hit
    weights = {code: weight for code, _, weight, _ in RULES}
    score = float(min(100, sum(weights[code] for code in merged)))
    return score, list(merged.values())


def summarize(hits: list[Hit]) -> dict[str, int]:
    return {hit.code: hit.count for hit in hits}


# ---------------------------------------------------------------- 清理层（阶段 C）
#
# A 级（safe）：确定可以整段删除、删掉后纯文本语义不变的内容。
# B 级（repair）：在 A 级基础上，额外修复「双重编码」乱码与删除无信息占位串。
# C 级：永不自动处理，`clean_text` 不碰。

MODES = ("safe", "repair")

# A 级：NUL/转义空字符、二进制头、C0/C1 控制字符（保留 \t\n\r）、HTML/文档转换残渣。
# 二进制头必须排在控制字符之前：`PK\x03\x04` 中的 \x03\x04 会先被控制字符规则吃掉。
# 这里只删 `PK\x03\x04` 文件头；`Microsoft Word` / `Normal.dot` 等可能仍属正文，归 C 级。
_SAFE_SUBS: tuple[tuple[str, re.Pattern, str], ...] = (
    ("nul_or_escape", re.compile(r"\x00|\\x00|\\u0000"), ""),
    ("convert_artifact", re.compile(r"PK\x03\x04"), ""),
    ("control_char", re.compile(r"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f]"), ""),
    ("html_residue", re.compile(
        r"<o:p[^>]*>|</o:p>|<w:[^>]*>|</w:[^>]*>|<![CDATA[|]]>"
        r"|<!--.*?-->|<!--|\{HYPERLINK[^}]*\}"
        r"|<style[^>]*>.*?</style>|<style[^>]*>",
        re.IGNORECASE | re.DOTALL,
    ), ""),
)

# B 级：UTF-8 被按 cp1252 解码后的乱码串。只尝试「整段能无损解回 UTF-8」的片段，
# 解不回去的原样保留（例如单独的 `é`、`Ã` 不会被误改）。
_MOJIBAKE_RUN = re.compile(
    "[\u00c2-\u00f4]"
    "[\u0080-\u00ff\u20ac\u201a\u201e\u2026\u2030\u0160\u0161\u0152\u0153"
    "\u0178\u017d\u017e\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u2122]*"
)

# B 级：无信息占位串（`锟斤拷`/`烫烫烫` 是 GBK/UTF-8 双重编码的典型产物）
_PLACEHOLDERS = ("\u951f\u65a4\u62f7", "\u70eb\u70eb\u70eb")


def _apply_subs(text: str, removed: dict[str, int]) -> str:
    for code, pattern, replacement in _SAFE_SUBS:
        count = len(pattern.findall(text))
        if not count:
            continue
        removed[code] = removed.get(code, 0) + count
        text = pattern.sub(replacement, text)
    return text


def _repair_run(match: re.Match) -> str:
    raw = match.group(0)
    try:
        fixed = raw.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return raw
    return fixed


def _repair_text(text: str, removed: dict[str, int]) -> str:
    repaired = 0

    def _sub(match: re.Match) -> str:
        nonlocal repaired
        fixed = _repair_run(match)
        if fixed != match.group(0):
            repaired += 1
        return fixed

    text = _MOJIBAKE_RUN.sub(_sub, text)
    if repaired:
        removed["mojibake"] = removed.get("mojibake", 0) + repaired
    for placeholder in _PLACEHOLDERS:
        count = text.count(placeholder)
        if count:
            removed["mojibake"] = removed.get("mojibake", 0) + count
            text = text.replace(placeholder, "")
    return text


def clean_text(text: str | None, mode: str = "safe") -> tuple[str, dict[str, int]]:
    """按级别清理正文，返回 (清理后文本, 各规则移除数量)。

    只有 `mode="repair"` 才执行 B 级；C 级内容在两种模式下都保持不变。
    """
    if mode not in MODES:
        raise ValueError("未知清洗级别：%s" % mode)
    removed: dict[str, int] = {}
    text = _apply_subs(text or "", removed)
    if mode == "repair":
        text = _repair_text(text, removed)
    return text, removed


def plain_text(fragment: str | None) -> str:
    """去标签取纯文本（与编辑页 `docs_edit._plain_text` 同口径，用于涨版判定）。"""
    text = re.sub(r"<[^>]+>", " ", fragment or "")
    text = html.unescape(text)
    return re.sub(r"[\s\u00a0]+", " ", text).strip()


def rev_note(text: str) -> str:
    """修订记录里的说明段（T 型，与编辑页 `docs_edit._rev_note` 同格式）。"""
    clean = (text or "").replace("\x1e", " ").replace("\x1f", " ").strip()
    return ("T\x1f" + clean) if clean else ""
