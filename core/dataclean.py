"""稿件二次清洗的扫描层（只读）。

背景：旧系统把 Access 二进制 blob 还原成文档再转 HTML，个别稿件残留乱码、
控制字符或转换失败的工具痕迹。这里只做「发现问题」——按规则打分并给出片段，
不修改任何数据；真正的清理（apply）留到复核流程确定后再做，且必须先写
`DocRevision` 快照。

入口：`manage.py docclean scan`（--json / --csv / --min-score / --limit / --ids）。

判定原则：宁可漏报也不误报。所有规则只命中明确的异常字符或已知转换产物，
不按「像乱码的概率」猜；分数只用于排序，是否处理由人工决定。
"""

from __future__ import annotations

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
