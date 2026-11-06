"""检索匹配口径（PostgreSQL 生成列 + C collation）。

历史：MariaDB 时代没有中文分词器，只能用应用层 bigram（`DocTokens` /
`DocTitleTokens` 两列 + FULLTEXT 预筛）。切到 PG 后改用 `DocPlain` /
`DocTitlePlain` 生成列直接做包含匹配，token 列与 `searchsync` 已在
`0004_drop_token_columns` 中退役，MariaDB 仅作冷归档。

PG 上不能直接对这两列做 `__contains`：列 collation 是 `oa_ci`（ICU level1、
非确定性），裸 `LIKE` 必须逐行做完整 Unicode 折叠——2 万行、每篇 360 字实测
**32s**（全命中词也要 2.3s）。因此一律显式 `LOWER(col COLLATE "C") LIKE lower(kw)`：
只折叠 ASCII，仍保持 MariaDB `utf8mb4_unicode_ci` 那种「大小写不敏感包含」的语义，
实测 **30ms**；表达式与 `0003_pg_trgm_index` 建的 trgm 索引逐字一致，装了
pg_trgm 时还能再降到毫秒级。
"""

from __future__ import annotations

from django.db import connection
from django.db.models import Case, F, IntegerField, Q, When
from django.db.models.functions import Collate, Lower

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
