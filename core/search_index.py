"""中文检索的索引层：应用层二元组（bigram）+ MariaDB/MySQL 通用 FULLTEXT。

**这是临时缓解措施，不是终态。** MariaDB 上游正在加入 ngram 支持
（https://github.com/MariaDB/server/pull/6001），合入正式版并稳定后应切回原生的
`WITH PARSER ngram`（对 `DocTitlePlain` / `DocPlain` 直接建 FULLTEXT），届时本模块、
`manage.py searchsync`、`DocTokens`/`DocTitleTokens` 两列与保存路径里的同步调用都可
整体拆除；拆除清单与回滚步骤见 HANDOVER/08 的 A6「关于检索索引」。

为什么现在不用 ngram：`WITH PARSER ngram` 是 MySQL 5.7+ 专有能力，当前 MariaDB
没有该插件（实测报 `Function 'ngram' is not defined`）。而 MariaDB 的默认分词器
对中文按「非字母数字」切分，中文整句会被视为一个 token，搜「天气」命中 0 条。

平替做法（实测有效，且不改服务器参数）：
  1. 写入时把文本切成二元组，每对用下划线连接成 3 字符词元：`天气` → `天_气`；
     MariaDB 默认 `innodb_ft_min_token_size=3`，2 字符会被忽略，加下划线正好补齐；
  2. 词元**去重后**空格拼接存进 `DocTokens` / `DocTitleTokens` 列（去重后约
     1KB/千字正文，避免同一 bigram 重复占位）；
  3. 检索时把关键词按同一规则编码，`MATCH ... AGAINST('+天_气 +气很' IN BOOLEAN
     MODE)` 预筛，再叠加原来的 LIKE 精筛（bigram 分散命中不等于连续子串）。

短词退化：单字中文、1–2 字符英文无法构成 bigram，返回空串，调用方继续用 LIKE。

PostgreSQL：没有 ngram/FULLTEXT，改用 `DocPlain` / `DocTitlePlain` 生成列做包含匹配。
两列的 collation 是 `oa_ci`（ICU level1、非确定性），裸 `LIKE` 必须逐行做完整
Unicode 折叠——2 万行、每篇 360 字实测 **32s**（全命中词也要 2.3s）。因此 PG 分支
一律显式 `LOWER(col COLLATE "C") LIKE lower(kw)`：只折叠 ASCII，仍保持 MariaDB
`utf8mb4_unicode_ci` 那种「大小写不敏感包含」的语义，实测 **30ms**；表达式与
`0003_pg_trgm_index` 建的 trgm 索引逐字一致，装了 pg_trgm 时还能再降到毫秒级。
"""

from __future__ import annotations

import re

from django.db import connection
from django.db.models import Case, F, IntegerField, Q, When
from django.db.models.functions import Collate, Lower

CJK = r"\u4e00-\u9fff"
_TOKEN_RE = re.compile(r"[%s]+|[a-z0-9]+" % CJK)
_CJK_ONE = re.compile(r"^[%s]$" % CJK)
_TAG_RE = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>|<[^>]+>")
_SPACE_RE = re.compile(r"[\s\u00a0\u3000]+")


def strip_html(text: str) -> str:
    """去标签、反转义常见实体、压缩空白（索引层只需纯文本）。"""
    text = _TAG_RE.sub(" ", text or "")
    text = (text.replace("&nbsp;", " ").replace("&amp;", "&")
                .replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"'))
    return _SPACE_RE.sub(" ", text).strip()


def _pair(a: str, b: str) -> str:
    return a + "_" + b


def _pad(word: str) -> str:
    """英文数字词补足到 3 字符，越过 min_token_size 门槛。"""
    return word if len(word) >= 3 else word + "_" * (3 - len(word))


def tokens_of(text: str) -> str:
    """文本 → 去重后的词元串（写入列用）。"""
    plain = strip_html(text).lower()
    out: set[str] = set()
    for m in _TOKEN_RE.finditer(plain):
        chunk = m.group(0)
        if _CJK_ONE.match(chunk[0]):
            if len(chunk) == 1:
                out.add(chunk + "__")      # 孤立单字补足 3 字符
            else:
                for i in range(len(chunk) - 1):
                    out.add(_pair(chunk[i], chunk[i + 1]))
        else:
            out.add(_pad(chunk))
    return " ".join(sorted(out))


def query_expr(keyword: str) -> str:
    """关键词 → MATCH 查询串（`+` 前缀表示必须命中）；不可编码时返回空串。

    注意英文/数字：索引里存的是**原词**（不足 3 字符的才补 `_`），因此查询不能
    对短词补位去匹配（`dd` 补成 `dd_` 永远配不上已存的 `ddd`）；不足 3 字符
    直接返回空串交给 LIKE，避免「搜不出结果」。
    """
    kw = (keyword or "").strip().lower()
    if not kw:
        return ""
    if re.fullmatch(r"[%s]+" % CJK, kw):
        if len(kw) == 1:
            return ""                       # 单字：交给 LIKE
        return " ".join("+" + _pair(kw[i], kw[i + 1]) for i in range(len(kw) - 1))
    if re.fullmatch(r"[a-z0-9]+", kw):
        return "+" + kw if len(kw) >= 3 else ""
    return ""                               # 混合关键词（空格/标点）：交给 LIKE


def like_pattern(keyword: str) -> str:
    """精筛用的 LIKE 模式（与旧行为一致：包含匹配）。"""
    return "%" + keyword + "%"


# ---------------------------------------------------------------- 包含匹配口径
# PG 上不能直接对这两列做 `__contains`：collation 是非确定性的（见模块说明）。
# 做法是先把列转成 `LOWER(col COLLATE "C")` 注解，再对该注解做 `__contains`；
# 过滤条件与 trgm 索引表达式因此逐字一致。
PG_TITLE = "kw_title"
PG_BODY = "kw_body"


def kw_annotations(scope: str = "") -> dict:
    """检索关键字过滤所需的注解（PG 专用；其余库返回空字典）。"""
    if connection.vendor != "postgresql":
        return {}
    exprs: dict = {}
    if scope != "content":
        exprs[PG_TITLE] = Lower(Collate(F("DocTitlePlain"), "C"))
    if scope != "title":
        exprs[PG_BODY] = Lower(Collate(F("DocPlain"), "C"))
    return exprs


def kw_predicate(keyword: str, scope: str = "") -> Q:
    """「标题/正文包含关键字」的过滤条件；scope 为空表示两者皆可。"""
    if connection.vendor == "postgresql":
        key = keyword.lower()
        title = Q(**{PG_TITLE + "__contains": key})
        body = Q(**{PG_BODY + "__contains": key})
    else:
        title = Q(DocTitlePlain__contains=keyword)
        body = Q(DocPlain__contains=keyword)
    if scope == "title":
        return title
    if scope == "content":
        return body
    return title | body


def title_hit_case(keyword: str) -> Case:
    """标题命中记 1（检索结果按「标题命中优先」排序）。

    依赖 `kw_annotations(scope)` 已经把 `kw_title` 加进查询（PG 分支）；
    调用方必须在此之前 annotate 过，且 scope 不能是 `content`。
    """
    if connection.vendor == "postgresql":
        cond = Q(**{PG_TITLE + "__contains": keyword.lower()})
    else:
        cond = Q(DocTitlePlain__contains=keyword)
    return Case(When(cond, then=1), default=0, output_field=IntegerField())


_STATE = {"checked": False, "ok": False}

# 索引名 → 必须包含的列。只数「有几个 FULLTEXT」不够：历史上 `ft_doc_both`
# 可能只建了标题列，计数仍是 3，但正文查询会被预筛漏掉（生产曾出现「正文命中缺失」）。
EXPECTED_FULLTEXT = {
    "ft_doc_title_tokens": {"DocTitleTokens"},
    "ft_doc_tokens": {"DocTokens"},
    "ft_doc_both": {"DocTitleTokens", "DocTokens"},
}


def reset_cache() -> None:
    """DDL 变更后（或测试里）重新探测。"""
    _STATE["checked"] = False
    _STATE["ok"] = False


def fulltext_columns() -> dict[str, set[str]]:
    """读取 doc 表所有 FULLTEXT 的列组成（索引名 → 列集合）。"""
    from django.db import connection

    result: dict[str, set[str]] = {}
    with connection.cursor() as cur:
        cur.execute(
            "SELECT index_name, column_name FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='doc' "
            "AND index_type='FULLTEXT' ORDER BY index_name, seq_in_index"
        )
        for name, column in cur.fetchall():
            result.setdefault(name, set()).add(column)
    return result


def available() -> bool:
    """检索索引是否就绪（两个 token 列 + 三个 FULLTEXT，且列组成正确）。

    调用方在未就绪时**降级为纯 LIKE**：曾经因为「代码先上线、DDL 没执行」，
    `MATCH(DocTokens)` 直接 Unknown column → 检索页 500。降级慢一点，但不会挂。
    结果按进程缓存，`--init` 后重启服务即可（或用 reset_cache 显式刷新）。
    """
    if _STATE["checked"]:
        return _STATE["ok"]
    if connection.vendor != "mysql":
        # 只有 MariaDB/MySQL 有 bigram FULLTEXT 预筛；PG 直接用生成列（见模块说明），
        # 这里明确返回 False，避免在 PG 上白跑一次必然报错的 information_schema 探测。
        _STATE["checked"], _STATE["ok"] = True, False
        return False
    ok = False
    try:
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM information_schema.columns "
                "WHERE table_schema=DATABASE() AND table_name='doc' "
                "AND column_name IN ('DocTitleTokens','DocTokens')")
            columns = cur.fetchone()[0]
        actual = fulltext_columns()
        ok = columns >= 2 and all(
            actual.get(name) == cols for name, cols in EXPECTED_FULLTEXT.items()
        )
    except Exception:  # noqa: BLE001 —— 探测失败按不可用处理，宁可慢不可挂
        ok = False
    _STATE["checked"], _STATE["ok"] = True, ok
    return ok
