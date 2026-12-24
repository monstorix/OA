"""稿件署名里的合作记者智能识别。

生产端记者习惯在标题或正文里直接署名，格式因机构而异：可能是
「记者/张三」「记者：张三、李四」「本台记者 张三 李四」，也可能只是一行
「张三 李四」。这里不强行解析某一种署名模板，而是复用标签归类的思路：
把稿件标题与正文转成可扫描文本，用已注册用户的用户名做确定性匹配。

匹配约定：
- 用户名去首尾空白后少于 2 个字符不参与匹配，避免单字账号误伤正文；
- 多个用户名命中时按“最长优先、从左到右”消费文本，例如同时注册了
  「张三」与「张三丰」时，「张三丰」只命中长名，不会被拆出短名；
- 纯 ASCII 用户名要求词边界，避免「li」命中「link」；中文名按原文子串匹配，
  以兼容「记者张三」这类不带分隔符的署名习惯；
- 返回结果按首次出现顺序排列，并带上来源（标题/正文）与命中次数，供
  编辑页「智能建议」与保存时自动挂接共用。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_ASCII_WORD_RE = re.compile(r"^[A-Za-z0-9_]+$")


@dataclass(frozen=True)
class _Candidate:
    id: int
    name: str
    key: str


def _iter_candidates(candidates):
    """兼容字典、模型对象与 (id, name) 二元组，便于纯函数测试。"""
    for item in candidates or ():
        if isinstance(item, dict):
            uid = item.get("id")
            name = item.get("name") or item.get("username") or ""
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            uid, name = item[0], item[1]
        else:
            uid = getattr(item, "id", None)
            name = getattr(item, "username", "") or ""
        try:
            uid = int(uid or 0)
        except (TypeError, ValueError):
            uid = 0
        name = str(name or "").strip()
        if uid <= 0 or len(name) < 2:
            continue
        yield _Candidate(id=uid, name=name, key=name.casefold())


def registered_candidates():
    """读取全部已注册用户名；账号停用后历史署名仍可能需要关联。"""
    from core.models import OAUser

    rows = (
        OAUser.objects.exclude(username="")
        .order_by("id")
        .values_list("id", "username")
    )
    return [{"id": int(uid), "name": name or ""} for uid, name in rows]


def _build_matcher(candidates):
    ordered: list[_Candidate] = []
    lookup: dict[str, _Candidate] = {}
    for cand in sorted(candidates, key=lambda c: (-len(c.key), c.name, c.id)):
        if cand.key in lookup:
            continue
        lookup[cand.key] = cand
        ordered.append(cand)
    if not ordered:
        return None, lookup
    parts = []
    for cand in ordered:
        escaped = re.escape(cand.name)
        if _ASCII_WORD_RE.match(cand.name):
            parts.append(r"(?<![A-Za-z0-9_])" + escaped + r"(?![A-Za-z0-9_])")
        else:
            parts.append(escaped)
    try:
        pattern = re.compile("|".join(parts), re.IGNORECASE)
    except re.error:  # pragma: no cover - 用户名不应产生非法正则
        return None, {}
    return pattern, lookup


def _collect_matches(text, pattern, lookup):
    """返回 [(candidate, hit_count), ...]，按首次出现顺序。"""
    if not text or pattern is None:
        return []
    counts: dict[int, int] = {}
    order: list[int] = []
    by_id: dict[int, _Candidate] = {}
    for match in pattern.finditer(text):
        cand = lookup.get((match.group(0) or "").casefold())
        if cand is None:
            continue
        if cand.id not in counts:
            order.append(cand.id)
            counts[cand.id] = 0
            by_id[cand.id] = cand
        counts[cand.id] += 1
    return [(by_id[uid], counts[uid]) for uid in order]


def detect_reporters(title, content="", *, candidates=None) -> list[dict]:
    """扫描标题与正文中的已注册用户名，返回候选取合作记者列表。

    返回每一项包含 id/name/hits/sources/reason，顺序与署名首次出现一致。
    传入 ``candidates`` 可复用调用方已读取的用户列表（模型或字典均可）；
    不传时读取全部已注册用户。
    """
    if candidates is None:
        candidates = registered_candidates()
    prepared = list(_iter_candidates(candidates))
    pattern, lookup = _build_matcher(prepared)
    if pattern is None:
        return []

    try:
        from core.api.text import html_to_plain

        body = html_to_plain(content or "")
    except Exception:  # noqa: BLE001 —— 正文解析失败退化为去标签，不阻断保存
        body = re.sub(r"<[^>]+>", " ", str(content or ""))

    merged: dict[int, dict] = {}
    order: list[int] = []
    for label, text in (("标题", str(title or "")), ("正文", body)):
        for cand, count in _collect_matches(text, pattern, lookup):
            entry = merged.get(cand.id)
            if entry is None:
                entry = {
                    "id": cand.id,
                    "name": cand.name,
                    "hits": 0,
                    "sources": [],
                }
                merged[cand.id] = entry
                order.append(cand.id)
            if label not in entry["sources"]:
                entry["sources"].append(label)
            entry["hits"] += count
    result = []
    for uid in order:
        entry = merged[uid]
        result.append({
            **entry,
            "reason": "%s中检测到署名" % "、".join(entry["sources"]),
        })
    return result


def parse_ids(raw) -> list[int]:
    """解析逗号分隔的正整数 ID，去重并保持顺序。"""
    out: list[int] = []
    seen: set[int] = set()
    for piece in str(raw or "").split(","):
        piece = piece.strip()
        if not piece:
            continue
        try:
            uid = int(piece)
        except ValueError:
            continue
        if uid > 0 and uid not in seen:
            seen.add(uid)
            out.append(uid)
    return out


def merge_rep_list(raw, extra_ids, *, ignore_ids=()) -> str:
    """把识别出的记者并入表单提交的记者清单；显式提交的 ID 始终保留。"""
    ids = parse_ids(raw)
    seen = set(ids)
    ignored = {int(uid) for uid in (ignore_ids or ()) if int(uid or 0) > 0}
    for uid in extra_ids or ():
        uid = int(uid or 0)
        if uid <= 0 or uid in seen or uid in ignored:
            continue
        ids.append(uid)
        seen.add(uid)
    return ",".join(str(uid) for uid in ids)


def remove_rep_id(raw, uid) -> str:
    """从逗号分隔的记者清单中移除指定 ID（其余 ID 顺序保持不变）。"""
    target = int(uid or 0)
    return ",".join(str(item) for item in parse_ids(raw) if item != target)


def pick_main_reporter(
    detected_ids,
    *,
    current_main: int,
    submitter_id: int,
    ignore_ids=(),
    touched: bool = False,
) -> int:
    """判断是否应把署名中的第一位已注册记者自动提升为主记者。

    只在“代交”特征成立时改派，避免编辑正常改稿时误伤人工设置的主记者：
    - 当前主记者就是提交人本人（新建稿默认本人 / 旧稿主记者仍是本人）；
    - 提交人本人没有出现在任何署名命中里；
    - 本次没有手动改派主记者（编辑页会带 mainReporterTouched）；
    - 去掉本次显式移除的识别项后仍有候选，取首次出现者。
    返回应改派的主记者 ID；不满足条件返回 0。
    """
    detected = [int(uid) for uid in (detected_ids or ()) if int(uid or 0) > 0]
    submitter = int(submitter_id or 0)
    current = int(current_main or 0)
    if touched or submitter <= 0 or current != submitter:
        return 0
    if submitter in detected:
        return 0
    ignored = {int(uid) for uid in (ignore_ids or ()) if int(uid or 0) > 0}
    for uid in detected:
        if uid not in ignored:
            return uid
    return 0


def bind_reporters(doc_id: int, user_ids) -> int:
    """把识别出的有效用户补绑为稿件合作记者，已有的不重复写入。"""
    from core.models import DocReporter, OAUser

    ids = parse_ids(",".join(str(uid) for uid in (user_ids or ())))
    if not ids:
        return 0
    valid = set(
        OAUser.objects.filter(id__in=ids).values_list("id", flat=True)
    )
    pairs = [(int(doc_id), uid) for uid in ids if uid in valid]
    if not pairs:
        return 0
    before = DocReporter.objects.filter(
        doc_id=doc_id, user_id__in=[uid for _, uid in pairs]
    ).count()
    DocReporter.objects.bulk_create(
        [DocReporter(doc_id=doc_id, user_id=uid, score=None) for _, uid in pairs],
        ignore_conflicts=True,
    )
    return max(0, len(pairs) - before)
