"""API Token 的数据可见范围（行级策略）。

scope 是“能力”，这里只处理“哪些行”。策略存为 JSON，管理页/CLI 写入时
统一走 ``normalize_data_scope``，API 端点通过 ``DataScope`` 过滤查询。

约定：
- 同一字段内多值 OR；不同字段之间 AND；
- ``mode=all`` 表示不限制（旧 token 兼容）；
- ``mode=restricted`` 且没有有效条件时，返回空集，而不是退化成全站。
"""

from __future__ import annotations

import json

from django.db.models import Q

from core.api.scopes import SCOPE_DOCS_DELETED_READ

MAX_LIST = 500


def _platform_names() -> list[dict]:
    from core import platforms as platform_service

    return platform_service.all_platforms()


def _allowed_platform_codes() -> set[str]:
    return {str(item["code"]) for item in _platform_names()}


def all_data_scope() -> dict:
    return {
        "version": 1,
        "docs": {"mode": "all"},
        "rundowns": {"mode": "all"},
    }


def _error(message: str) -> ValueError:
    return ValueError(message)


def _int_list(value, name: str, *, allowed=None, positive=False) -> list[int]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [part for part in value.replace(" ", "").split(",") if part]
    if not isinstance(value, (list, tuple)):
        raise _error("%s 应为整数列表" % name)
    result: list[int] = []
    for raw in value:
        try:
            item = int(raw)
        except (TypeError, ValueError) as exc:
            raise _error("%s 含非整数：%r" % (name, raw)) from exc
        if positive and item <= 0:
            raise _error("%s 必须为正整数" % name)
        if allowed is not None and item not in allowed:
            raise _error("%s 含非法值：%s" % (name, item))
        if item not in result:
            result.append(item)
    if len(result) > MAX_LIST:
        raise _error("%s 最多 %d 项" % (name, MAX_LIST))
    return result


def _str_list(value, name: str, *, allowed=None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [part.strip() for part in value.replace("，", ",").split(",") if part.strip()]
    if not isinstance(value, (list, tuple)):
        raise _error("%s 应为名称列表" % name)
    result: list[str] = []
    for raw in value:
        text = str(raw or "").strip()[:50]
        if allowed is not None and text not in allowed:
            raise _error("%s 含非法值：%s" % (name, text))
        if text and text not in result:
            result.append(text)
    if len(result) > MAX_LIST:
        raise _error("%s 最多 %d 项" % (name, MAX_LIST))
    return result


def normalize_data_scope(raw) -> dict:
    """把管理页/CLI 的输入规范成稳定 JSON；非法输入抛 ValueError。"""
    if raw in (None, "", {}, []):
        return all_data_scope()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise _error("可见范围不是合法 JSON") from exc
    if not isinstance(raw, dict):
        raise _error("可见范围必须是对象")

    result = all_data_scope()
    docs = raw.get("docs") or {}
    rundowns = raw.get("rundowns") or {}
    if not isinstance(docs, dict) or not isinstance(rundowns, dict):
        raise _error("docs/rundowns 必须是对象")

    docs_mode = (docs.get("mode") or "all").strip().lower()
    if docs_mode not in ("all", "restricted"):
        raise _error("docs.mode 只能是 all/restricted")
    if docs_mode == "restricted":
        result["docs"] = {
            "mode": "restricted",
            "reporter_ids": _int_list(docs.get("reporter_ids"), "docs.reporter_ids", positive=True),
            "tag_ids": _int_list(docs.get("tag_ids"), "docs.tag_ids", positive=True),
            "types": _str_list(
                docs.get("types"), "docs.types", allowed=_allowed_platform_codes()
            ),
            "statuses": _int_list(docs.get("statuses"), "docs.statuses", allowed=(0, 1, 2)),
            "pool": _int_list(docs.get("pool"), "docs.pool", allowed=(0, 1)),
        }

    rundown_mode = (rundowns.get("mode") or "all").strip().lower()
    if rundown_mode not in ("all", "restricted"):
        raise _error("rundowns.mode 只能是 all/restricted")
    if rundown_mode == "restricted":
        result["rundowns"] = {
            "mode": "restricted",
            "colnames": _str_list(rundowns.get("colnames"), "rundowns.colnames"),
            "ids": _int_list(rundowns.get("ids"), "rundowns.ids", positive=True),
        }
    return result


def validate_data_scope(raw) -> str:
    """返回错误文案；空串表示合法。"""
    try:
        normalize_data_scope(raw)
    except ValueError as exc:
        return str(exc)
    return ""


def data_scope_summary(raw) -> str:
    data = normalize_data_scope(raw)
    docs, rundowns = data["docs"], data["rundowns"]
    parts: list[str] = []
    if docs.get("mode") == "all":
        parts.append("稿件：全站")
    else:
        labels = []
        if docs.get("reporter_ids"):
            labels.append("记者 %d 人" % len(docs["reporter_ids"]))
        if docs.get("tag_ids"):
            labels.append("标签 %d 个" % len(docs["tag_ids"]))
        if docs.get("types"):
            names = {str(item["code"]): item["name"] for item in _platform_names()}
            labels.append(
                "平台 %s"
                % "/".join(names.get(str(value), str(value)) for value in docs["types"])
            )
        if docs.get("statuses"):
            labels.append("状态 %s" % "/".join(map(str, docs["statuses"])))
        if docs.get("pool"):
            labels.append("池 %s" % "/".join(map(str, docs["pool"])))
        parts.append("稿件：" + ("、".join(labels) if labels else "无"))
    if rundowns.get("mode") == "all":
        parts.append("串联单：全部")
    else:
        labels = []
        if rundowns.get("colnames"):
            labels.append("栏目 %d 个" % len(rundowns["colnames"]))
        if rundowns.get("ids"):
            labels.append("指定 %d 份" % len(rundowns["ids"]))
        parts.append("串联单：" + ("、".join(labels) if labels else "无"))
    return "；".join(parts)


class VisibilityPolicy:
    """数据可见范围策略接口：视图只通过它过滤/判定，不直接读内部字典。"""

    def include_deleted_allowed(self) -> bool:
        return SCOPE_DOCS_DELETED_READ in self.scopes

    def filter_docs(self, queryset):
        raise NotImplementedError

    def filter_rundowns(self, queryset):
        raise NotImplementedError

    def filter_tags(self, queryset):
        raise NotImplementedError

    def filter_rundown_cols(self, queryset):
        raise NotImplementedError

    def can_see_doc(self, doc) -> bool:
        raise NotImplementedError

    def can_see_rundown(self, rundown) -> bool:
        raise NotImplementedError

    def summary(self) -> str:
        raise NotImplementedError


class UserVisibilityPolicy(VisibilityPolicy):
    """PAT/OAuth 等个人凭据：按用户当前身份组可见范围实时推导。"""

    def __init__(self, user, scopes=()):
        self.user = user
        self.scopes = set(scopes or ())
        from core import scope as scope_service

        self.docs_mode = (
            "all"
            if scope_service.scope_of(user) == scope_service.SCOPE_ALL
            else "restricted"
        )

    @property
    def data(self) -> dict:
        """兼容旧诊断/摘要访问；不要在新视图里直接依赖。"""
        return {
            "version": 1,
            "docs": {"mode": self.docs_mode},
            "rundowns": {"mode": "all"},
        }

    def filter_docs(self, queryset):
        from core import scope as scope_service

        return queryset.filter(scope_service.filter_q(self.user)).distinct()

    def filter_rundowns(self, queryset):
        from core import rbac

        if rbac.has_perm(self.user, "rundown.use"):
            return queryset
        return queryset.none()

    def filter_tags(self, queryset):
        from core.models import Doc, DocTag

        if self.docs_mode != "restricted":
            return queryset
        visible_docs = self.filter_docs(Doc.objects.all()).values("id")
        return queryset.filter(
            id__in=DocTag.objects.filter(doc_id__in=visible_docs).values("tag_id")
        )

    def filter_rundown_cols(self, queryset):
        # 与旧口径一致：个人凭据的栏目字典不按行级范围裁剪（端点仍校验 rundown.use scope）。
        return queryset

    def can_see_doc(self, doc) -> bool:
        from core import scope as scope_service

        return scope_service.can_see(self.user, doc)

    def can_see_rundown(self, rundown) -> bool:
        from core.models import Rundown

        return self.filter_rundowns(Rundown.objects.filter(pk=rundown.pk)).exists()

    def summary(self) -> str:
        from core import rbac
        from core import scope as scope_service

        parts = [
            "随账号：%s" % scope_service.title_of(scope_service.scope_of(self.user))
        ]
        parts.append(
            "串联单：全部" if rbac.has_perm(self.user, "rundown.use") else "串联单：不可见"
        )
        return "；".join(parts)


class TokenVisibilityPolicy(VisibilityPolicy):
    """服务令牌：按存储的静态 ``data_scope`` JSON 过滤。"""

    def __init__(self, data_scope=None, scopes=()):
        self.scopes = set(scopes or ())
        self.data = normalize_data_scope(data_scope)

    def filter_docs(self, queryset):
        from core.models import DocReporter, DocTag

        docs = self.data["docs"]
        if docs.get("mode") != "restricted":
            return queryset
        applied = False
        reporter_ids = docs.get("reporter_ids") or []
        if reporter_ids:
            co_docs = DocReporter.objects.filter(
                user_id__in=reporter_ids).values("doc_id")
            queryset = queryset.filter(
                Q(reporter_id__in=reporter_ids) | Q(id__in=co_docs))
            applied = True
        tag_ids = docs.get("tag_ids") or []
        if tag_ids:
            queryset = queryset.filter(
                id__in=DocTag.objects.filter(tag_id__in=tag_ids).values("doc_id"))
            applied = True
        for key, field in (("types", "platform_id"), ("statuses", "status"), ("pool", "pool")):
            values = docs.get(key) or []
            if values:
                queryset = queryset.filter(**{field + "__in": values})
                applied = True
        return queryset.distinct() if applied else queryset.none()

    def filter_rundowns(self, queryset):
        rundowns = self.data["rundowns"]
        if rundowns.get("mode") != "restricted":
            return queryset
        colnames = rundowns.get("colnames") or []
        ids = rundowns.get("ids") or []
        condition = None
        if colnames:
            from core import columns as column_service

            # 默认栏目 ∪ 条目栏目（含旧字符串回退），多栏目节目单不越权也不漏筛
            for name in colnames:
                cond = column_service.rundown_column_q(name)
                condition = cond if condition is None else (condition | cond)
        if ids:
            condition = (condition | Q(id__in=ids)) if condition is not None else Q(id__in=ids)
        return queryset.filter(condition) if condition is not None else queryset.none()

    def filter_tags(self, queryset):
        from core.models import Doc, DocTag

        docs = self.data["docs"]
        if docs.get("mode") != "restricted":
            return queryset
        tag_ids = docs.get("tag_ids") or []
        if tag_ids:
            return queryset.filter(id__in=tag_ids)
        visible_docs = self.filter_docs(Doc.objects.all()).values("id")
        return queryset.filter(
            id__in=DocTag.objects.filter(doc_id__in=visible_docs).values("tag_id")
        )

    def filter_rundown_cols(self, queryset):
        from core.models import Rundown

        rundowns = self.data["rundowns"]
        if rundowns.get("mode") != "restricted":
            return queryset
        from core import columns as column_service

        allowed = set(rundowns.get("colnames") or [])
        visible_ids = list(
            self.filter_rundowns(Rundown.objects.all()).values_list("id", flat=True)
        )
        for names in column_service.rundown_columns_map(visible_ids).values():
            allowed.update(names)
        if not allowed:
            return queryset.none()
        return queryset.filter(name__in=allowed)

    def can_see_doc(self, doc) -> bool:
        from core.models import Doc

        return self.filter_docs(Doc.objects.filter(pk=doc.pk)).exists()

    def can_see_rundown(self, rundown) -> bool:
        from core.models import Rundown

        return self.filter_rundowns(Rundown.objects.filter(pk=rundown.pk)).exists()

    def summary(self) -> str:
        return data_scope_summary(self.data)


class DataScope:
    """已编译的数据范围门面；随请求创建，不做跨请求缓存。

    内部委托 ``UserVisibilityPolicy``（个人凭据）或 ``TokenVisibilityPolicy``
    （服务令牌）；保留旧构造参数与 ``from_token`` 兼容调用。
    """

    def __init__(self, data_scope=None, scopes=(), user=None):
        if user is not None:
            self.policy = UserVisibilityPolicy(user, scopes)
        else:
            self.policy = TokenVisibilityPolicy(data_scope, scopes)
        self.scopes = self.policy.scopes
        self.user = user

    @classmethod
    def for_credential(cls, credential):
        scopes = credential.effective_scopes()
        actor = getattr(credential, "actor_user", None)
        if actor is not None:
            return cls(scopes=scopes, user=actor)
        return cls(getattr(credential, "data_scope", None), scopes)

    @classmethod
    def from_token(cls, token, user=None, scopes=None):
        from core.api.auth import parse_scopes

        if user is not None:
            chosen = parse_scopes(token.scopes) if scopes is None else list(scopes)
            return cls(scopes=chosen, user=user)
        declared = parse_scopes(token.scopes) if scopes is None else list(scopes)
        return cls(getattr(token, "data_scope", None), declared)

    @property
    def data(self) -> dict:
        return self.policy.data

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes

    def include_deleted_allowed(self) -> bool:
        return self.policy.include_deleted_allowed()

    def filter_docs(self, queryset):
        return self.policy.filter_docs(queryset)

    def filter_rundowns(self, queryset):
        return self.policy.filter_rundowns(queryset)

    def filter_tags(self, queryset):
        return self.policy.filter_tags(queryset)

    def filter_rundown_cols(self, queryset):
        return self.policy.filter_rundown_cols(queryset)

    def can_see_doc(self, doc) -> bool:
        return self.policy.can_see_doc(doc)

    def can_see_rundown(self, rundown) -> bool:
        return self.policy.can_see_rundown(rundown)

    def summary(self) -> str:
        return self.policy.summary()
