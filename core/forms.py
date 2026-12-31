"""Django Forms 模块：用户、标签、平台、归类规则与 API 令牌表单。

表单只负责校验与字段清洗，错误文案和页面协议与旧实现保持一致。
"""

from __future__ import annotations

import re
from collections import OrderedDict
from datetime import date, timedelta

from django import forms
from django.db.models import Q

from core.common import parse_date, parse_ids, password_error, to_int, username_error
from core.models import FormType, OAUser, Platform, StaticToken, Tag, TagRule
from core.print_corrections import DOCFORM_FIELDS, RUNDOWN_HEAD_FIELDS, RUNDOWN_ITEM_FIELDS
from core.tagconfig import tag_color


class _MultiValueWidget(forms.SelectMultiple):
    def value_from_datadict(self, data, files, name):
        if hasattr(data, "getlist"):
            return data.getlist(name)
        value = data.get(name)
        if isinstance(value, (list, tuple)):
            return list(value)
        return [] if value in (None, "") else [value]


class _StringListField(forms.Field):
    widget = _MultiValueWidget

    def to_python(self, value):
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            value = [value]
        return [str(item).strip() for item in value if str(item).strip()]


def _group_input(data, name: str = "groups", legacy: str = "group"):
    """兼容旧单组字段：POST/字典只有 legacy 字段时提升为多组列表。"""
    if data is None:
        return data
    if hasattr(data, "getlist"):
        if data.getlist(name):
            return data
        legacy_values = [v for v in data.getlist(legacy) if str(v).strip()]
        if not legacy_values:
            return data
        copied = data.copy()
        copied.setlist(name, legacy_values)
        return copied
    if data.get(name):
        return data
    legacy_value = data.get(legacy)
    if legacy_value in (None, ""):
        return data
    copied = dict(data)
    copied[name] = (
        list(legacy_value) if isinstance(legacy_value, (list, tuple))
        else [legacy_value]
    )
    return copied


def _clean_group_keys(raw_keys, allowed_groups) -> list[str]:
    keys = []
    for raw in raw_keys or []:
        key = str(raw or "").strip()
        if key and key not in keys:
            keys.append(key)
    if not keys:
        raise forms.ValidationError("请至少选择一个身份组")
    allowed = {item["key"] for item in allowed_groups}
    if any(key not in allowed for key in keys):
        raise forms.ValidationError("身份组无效或当前账号无权授予该身份组")
    return keys


class UserCreateForm(forms.Form):
    """新建账号（可多选身份组）。

    `groups` 由视图传入（可授予身份组列表），用于校验 `groups` 是否合法——
    避免 Form 直接依赖 rbac 配置，保持可测试性。
    """

    # 空值文案要与迁移前的页面一致（Django 默认是「这个字段是必填项。」）
    username = forms.CharField(error_messages={"required": "用户名不能为空"})
    password = forms.CharField(error_messages={"required": "密码必须为 8-64 位"})
    password2 = forms.CharField(error_messages={"required": "请再次输入密码"})
    groups = _StringListField(
        required=True, error_messages={"required": "请至少选择一个身份组"}
    )

    def __init__(self, data=None, *args, groups=None, **kwargs):
        self.groups = groups or []
        super().__init__(_group_input(data), *args, **kwargs)

    def clean_username(self):
        name = (self.cleaned_data.get("username") or "").strip()
        error = username_error(name)
        if error:
            raise forms.ValidationError(error)
        if OAUser.objects.filter(username=name).exists():
            raise forms.ValidationError("该用户名已存在，请换一个")
        return name

    def clean_groups(self):
        return _clean_group_keys(self.cleaned_data.get("groups"), self.groups)

    def clean(self):
        data = super().clean()
        first, second = data.get("password"), data.get("password2")
        if first is None or second is None:
            return data            # 字段级错误已存在，交给上层展示
        error = password_error(first, second)
        if error:
            raise forms.ValidationError(error)
        return data

    @property
    def first_error(self) -> str:
        """把 Form 的错误压成单条文案（页面只有一个错误位）。"""
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


class UserBatchCreateForm(forms.Form):
    """批量新增账号：统一初始身份组（可多选）与初始密码，用户名按行/逗号分隔。"""

    MAX_USERS = 100

    usernames = forms.CharField(error_messages={"required": "请输入要创建的账号"})
    groups = _StringListField(
        required=True, error_messages={"required": "请至少选择一个身份组"}
    )
    password = forms.CharField(error_messages={"required": "密码不能为空"})
    password2 = forms.CharField(error_messages={"required": "请再次输入密码"})

    def __init__(self, data=None, *args, groups=None, **kwargs):
        self.groups = groups or []
        self.clean_names: list[str] = []
        super().__init__(_group_input(data), *args, **kwargs)

    def clean_usernames(self):
        raw = self.cleaned_data.get("usernames") or ""
        pieces = [
            piece.strip()
            for piece in re.split(r"[\r\n,，;；]+", raw)
            if piece.strip()
        ]
        if not pieces:
            raise forms.ValidationError("请输入要创建的账号")
        if len(pieces) > self.MAX_USERS:
            raise forms.ValidationError(f"单次最多创建 {self.MAX_USERS} 个账号")
        existing = {
            name.casefold()
            for name in OAUser.objects.filter(username__in=pieces)
            .values_list("username", flat=True)
        }
        errors: list[str] = []
        valid: list[str] = []
        seen: dict[str, int] = {}
        for index, name in enumerate(pieces, start=1):
            error = username_error(name)
            if error:
                errors.append("第 %d 行「%s」：%s" % (index, name, error))
                continue
            key = name.casefold()
            if key in seen:
                errors.append(
                    "第 %d 行「%s」：与第 %d 行重复" % (index, name, seen[key])
                )
                continue
            seen[key] = index
            if key in existing:
                errors.append("第 %d 行「%s」：该用户名已存在" % (index, name))
                continue
            valid.append(name)
        if errors:
            message = "；".join(errors[:6])
            if len(errors) > 6:
                message += " 等 %d 项问题" % len(errors)
            raise forms.ValidationError(message)
        self.clean_names = valid
        return "\n".join(valid)

    def clean_groups(self):
        return _clean_group_keys(self.cleaned_data.get("groups"), self.groups)

    def clean(self):
        data = super().clean()
        first, second = data.get("password"), data.get("password2")
        if first is None or second is None:
            return data
        error = password_error(first, second)
        if error:
            raise forms.ValidationError(error)
        return data

    @property
    def usernames_clean(self) -> list[str]:
        return list(self.clean_names)

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


class UserEditForm(forms.Form):
    """编辑账号：用户名/身份组（可多选）/可选改密（Forms 试点第二页）。"""

    username = forms.CharField(required=False)
    groups = _StringListField(
        required=True, error_messages={"required": "请至少选择一个身份组"}
    )
    password = forms.CharField(required=False)
    password2 = forms.CharField(required=False)

    def __init__(self, data=None, *args, groups=None, target=None, is_self=False,
                 current_group="", current_groups=(), admin_count_without_target=0,
                 role_capable_groups=(), **kwargs):
        self.groups = groups or []
        self.target = target
        self.is_self = is_self
        self.current_groups = tuple(current_groups) or (
            (current_group,) if current_group else ()
        )
        self.current_group = self.current_groups[0] if self.current_groups else ""
        self.admin_count_without_target = admin_count_without_target
        self.role_capable_groups = set(role_capable_groups)
        super().__init__(_group_input(data), *args, **kwargs)

    def clean(self):
        data = super().clean()
        if not data.get("groups"):
            return data
        keys = _clean_group_keys(data.get("groups"), self.groups)
        current_role = any(
            key in self.role_capable_groups for key in self.current_groups
        )
        new_role = any(key in self.role_capable_groups for key in keys)
        if self.is_self and current_role and not new_role:
            raise forms.ValidationError(
                "不能把自己的账号改成没有「权限设置」权限的组（会失去管理能力）"
            )
        name = (data.get("username") or "").strip()
        error = username_error(name)
        if error:
            raise forms.ValidationError(error)
        first = data.get("password") or ""
        second = data.get("password2") or ""
        if first.strip():
            error = password_error(first, second)
            if error:
                raise forms.ValidationError(error)
        duplicate = OAUser.objects.filter(username=name)
        if self.target is not None:
            duplicate = duplicate.exclude(pk=self.target.pk)
        if duplicate.exists():
            raise forms.ValidationError("该用户名已被其他用户占用")
        if (current_role and not new_role
                and self.admin_count_without_target <= 0):
            raise forms.ValidationError("至少保留一名能管理权限的账号")
        data["username"] = name
        data["groups"] = keys
        return data

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


class TagForm(forms.ModelForm):
    """新建/编辑标签（ModelForm 试点）。

    错误码沿用标签页既有的 ``?err=name|long|dup`` 重定向协议，
    文案与旧实现逐字一致；颜色仍按 ``tag_color`` 归一。
    """

    name = forms.CharField(required=False)
    color = forms.CharField(required=False)
    kind = forms.CharField(required=False)

    class Meta:
        model = Tag
        fields = ("name", "color", "kind")

    def _target_kind(self) -> int:
        raw = str(self.data.get("kind") or "")
        if raw == "2":
            return 2
        if raw == "4":
            return 4
        return 3

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("标签名称不能为空", code="name")
        if len(name) > 50:
            raise forms.ValidationError("标签名称不能超过 50 字", code="long")
        existing = Tag.objects.filter(name=name, kind=self._target_kind())
        if self.instance.pk:
            existing = existing.exclude(pk=self.instance.pk)
        if existing.exists():
            raise forms.ValidationError("同类型下同名标签已存在，请换个名称", code="dup")
        return name

    def clean_color(self):
        return tag_color(self.cleaned_data.get("color"))

    def clean_kind(self):
        raw = str(self.cleaned_data.get("kind") or "")
        if raw == "2":
            return 2
        if raw == "4":
            return 4
        return 3

    @property
    def first_error_code(self) -> str:
        for field, errors in self.errors.as_data().items():
            for error in errors:
                if error.code in ("name", "long", "dup"):
                    return error.code
        return "fail" if self.errors else ""


class PlatformForm(forms.Form):
    """平台新增/编辑表单；业务唯一性/默认平台约束仍由平台服务统一裁决。"""

    code = forms.CharField(required=False)
    name = forms.CharField(required=False)
    color = forms.CharField(required=False)
    icon = forms.CharField(required=False)
    sortno = forms.CharField(required=False)
    enabled = forms.CharField(required=False)
    is_default = forms.CharField(required=False)
    doctype_label = forms.CharField(required=False)
    scorable = forms.CharField(required=False)

    def __init__(self, *args, existing_code: str | None = None, **kwargs):
        self.existing_code = existing_code
        super().__init__(*args, **kwargs)

    def clean_code(self):
        if self.existing_code:
            return self.existing_code
        from core.platforms import normalize_code

        try:
            return normalize_code(self.cleaned_data.get("code"))
        except ValueError as exc:
            raise forms.ValidationError(str(exc), code="code") from exc

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()[:20]
        if not name:
            raise forms.ValidationError("平台名称不能为空", code="name")
        return name

    def clean_sortno(self):
        return to_int(self.cleaned_data.get("sortno"), 0)

    def clean_color(self):
        return (self.cleaned_data.get("color") or "").strip()

    def clean_icon(self):
        return (self.cleaned_data.get("icon") or "").strip()

    def clean_doctype_label(self):
        return (self.cleaned_data.get("doctype_label") or "").strip()[:30]

    @staticmethod
    def _flag(raw) -> bool:
        if isinstance(raw, bool):
            return raw
        return str(raw or "").strip() in ("1", "on", "true", "True")

    def clean_enabled(self):
        return self._flag(self.cleaned_data.get("enabled"))

    def clean_is_default(self):
        return self._flag(self.cleaned_data.get("is_default"))

    def clean_scorable(self):
        return self._flag(self.cleaned_data.get("scorable"))

    @property
    def first_error_code(self) -> str:
        if not self.errors:
            return ""
        for field, errors in self.errors.as_data().items():
            codes = {error.code for error in errors}
            if field == "code" or "code" in codes:
                return "p_code"
            if field == "name" or "name" in codes:
                return "p_name"
        return "p_fail"


def _positive_ints(values) -> list[int]:
    result: list[int] = []
    for raw in values or []:
        try:
            item = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if item > 0 and item not in result:
            result.append(item)
    return result


class ApiTokenForm(forms.Form):
    """API 令牌签发/编辑表单：字段解析、scope 与 data_scope 校验。"""

    name = forms.CharField(required=False)
    scopes = _StringListField(required=False)
    expires = forms.CharField(required=False)
    docs_mode = forms.CharField(required=False)
    reporter_ids = _StringListField(required=False)
    tag_ids = _StringListField(required=False)
    types = _StringListField(required=False)
    statuses = _StringListField(required=False)
    pool = _StringListField(required=False)
    rundown_mode = forms.CharField(required=False)
    colnames = _StringListField(required=False)
    rundown_ids = forms.CharField(required=False)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("请填写用途/调用方名称", code="name")
        if len(name) > 50:
            raise forms.ValidationError("用途/调用方名称不能超过 50 字", code="name")
        return name

    def clean_scopes(self):
        from core.api.auth import parse_scopes, scope_error

        cleaned = parse_scopes(",".join(self.cleaned_data.get("scopes") or []))
        error = scope_error(cleaned)
        if error:
            raise forms.ValidationError(error, code="scope")
        return cleaned

    def clean_expires(self):
        from core.api.tokens import parse_expires

        raw = (self.cleaned_data.get("expires") or "").strip()
        try:
            parse_expires(raw)
        except ValueError as exc:
            raise forms.ValidationError(str(exc), code="expires") from exc
        return raw

    def clean_docs_mode(self):
        return "all" if (self.cleaned_data.get("docs_mode") or "").strip() == "all" else "restricted"

    def clean_rundown_mode(self):
        return "all" if (self.cleaned_data.get("rundown_mode") or "").strip() == "all" else "restricted"

    def clean_reporter_ids(self):
        return _positive_ints(self.cleaned_data.get("reporter_ids"))

    def clean_tag_ids(self):
        return _positive_ints(self.cleaned_data.get("tag_ids"))

    def clean_statuses(self):
        return _positive_ints(self.cleaned_data.get("statuses"))

    def clean_pool(self):
        return _positive_ints(self.cleaned_data.get("pool"))

    def clean_types(self):
        from core import platforms as platform_service

        allowed = {item["code"] for item in platform_service.all_platforms()}
        result: list[str] = []
        for raw in self.cleaned_data.get("types") or []:
            code = str(raw or "").strip()
            if code in allowed and code not in result:
                result.append(code)
        return result

    def clean_colnames(self):
        return [str(item).strip()[:50] for item in self.cleaned_data.get("colnames") or []
                if str(item).strip()][:500]

    def clean_rundown_ids(self):
        return (self.cleaned_data.get("rundown_ids") or "").strip()

    def clean(self):
        from core.api.policy import normalize_data_scope

        data = super().clean()
        if self.errors:
            return data
        docs = {"mode": data.get("docs_mode") or "restricted"}
        if docs["mode"] == "restricted":
            docs.update({
                "reporter_ids": data.get("reporter_ids") or [],
                "tag_ids": data.get("tag_ids") or [],
                "types": data.get("types") or [],
                "statuses": data.get("statuses") or [],
                "pool": data.get("pool") or [],
            })
        rundowns = {"mode": data.get("rundown_mode") or "restricted"}
        if rundowns["mode"] == "restricted":
            rundown_ids = _positive_ints(
                (data.get("rundown_ids") or "").replace("，", ",").split(","))
            rundowns.update({
                "colnames": data.get("colnames") or [],
                "ids": rundown_ids,
            })
        try:
            data["data_scope"] = normalize_data_scope(
                {"docs": docs, "rundowns": rundowns})
        except ValueError as exc:
            raise forms.ValidationError(str(exc), code="scope") from exc
        return data

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""

    def page_data(self) -> dict:
        """给页面模板回显的 dict（校验失败时也保留用户输入）。"""
        if not self.is_bound:
            return dict(self.initial or {})
        source = self.data

        def values(name):
            if hasattr(source, "getlist"):
                return source.getlist(name)
            value = source.get(name)
            return list(value) if isinstance(value, (list, tuple)) else ([value] if value else [])

        from core import platforms as platform_service

        allowed = {item["code"] for item in platform_service.all_platforms()}
        types = []
        for raw in values("types"):
            code = str(raw or "").strip()
            if code in allowed and code not in types:
                types.append(code)
        return {
            "name": (source.get("name") or "").strip(),
            "scopes": [str(v) for v in values("scopes") if str(v)],
            "expires": (source.get("expires") or "").strip(),
            "docs_mode": "all" if source.get("docs_mode") == "all" else "restricted",
            "reporter_ids": _positive_ints(values("reporter_ids")),
            "tag_ids": _positive_ints(values("tag_ids")),
            "types": types,
            "statuses": _positive_ints(values("statuses")),
            "pool": _positive_ints(values("pool")),
            "rundown_mode": "all" if source.get("rundown_mode") == "all" else "restricted",
            "colnames": [str(v).strip() for v in values("colnames") if str(v).strip()][:500],
            "rundown_ids": (source.get("rundown_ids") or "").strip(),
        }


class PatTokenForm(forms.Form):
    """个人访问令牌（PAT）自助签发表单：名称、scope、有效期天数。"""

    name = forms.CharField(required=False)
    scopes = _StringListField(required=False)
    days = forms.CharField(required=False)

    def __init__(self, *args, allowed_scopes=None, **kwargs):
        self.allowed_scopes = set(allowed_scopes or [])
        super().__init__(*args, **kwargs)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("请填写用途/调用方名称", code="name")
        if len(name) > 50:
            raise forms.ValidationError("用途/调用方名称不能超过 50 字", code="name")
        return name

    def clean_scopes(self):
        from core.api.auth import parse_scopes, scope_error

        cleaned = parse_scopes(",".join(self.cleaned_data.get("scopes") or []))
        error = scope_error(cleaned)
        if error:
            raise forms.ValidationError(error, code="scope")
        denied = [scope for scope in cleaned if scope not in self.allowed_scopes]
        if denied:
            raise forms.ValidationError(
                "当前账号无权签发 scope：%s" % "、".join(denied), code="scope"
            )
        return cleaned

    def clean_days(self):
        from core.api.tokens import clean_pat_days

        raw = (self.cleaned_data.get("days") or "").strip()
        try:
            return clean_pat_days(raw)
        except ValueError as exc:
            raise forms.ValidationError(str(exc), code="days") from exc

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""

    def page_data(self) -> dict:
        from core.api.tokens import PAT_DEFAULT_DAYS

        if not self.is_bound:
            return {"name": "", "scopes": [], "days": str(PAT_DEFAULT_DAYS)}
        source = self.data

        def values(name):
            if hasattr(source, "getlist"):
                return source.getlist(name)
            value = source.get(name)
            return list(value) if isinstance(value, (list, tuple)) else ([value] if value else [])

        return {
            "name": (source.get("name") or "").strip(),
            "scopes": [str(v) for v in values("scopes") if str(v)],
            "days": (source.get("days") or str(PAT_DEFAULT_DAYS)).strip(),
        }


class OAuthClientForm(forms.Form):
    """OAuth 应用登记/编辑表单：名称、client_id、类型、允许 scope 与回调地址。"""

    name = forms.CharField(required=False)
    client_id = forms.CharField(required=False)
    is_public = forms.CharField(required=False)
    scopes = _StringListField(required=False)
    redirect_uris = forms.CharField(required=False)

    def clean_name(self):
        from core.oauth import _clean_client_name

        try:
            return _clean_client_name(self.cleaned_data.get("name") or "")
        except ValueError as exc:
            raise forms.ValidationError(str(exc), code="name") from exc

    def clean_client_id(self):
        from core.oauth import CLIENT_ID_RE

        cid = (self.cleaned_data.get("client_id") or "").strip()
        if cid and not CLIENT_ID_RE.match(cid):
            raise forms.ValidationError(
                "client_id 只能包含字母、数字、点、下划线与连字符，长度 3-64",
                code="client_id",
            )
        return cid

    def clean_is_public(self):
        raw = str(self.cleaned_data.get("is_public") or "1").strip()
        return raw != "0"

    def clean_scopes(self):
        from core.oauth import OAuthError, parse_scope_text

        raw = " ".join(self.cleaned_data.get("scopes") or [])
        try:
            scopes = parse_scope_text(raw)
        except OAuthError as exc:
            raise forms.ValidationError(exc.description, code="scope") from exc
        if not scopes:
            raise forms.ValidationError("至少需要一个允许的 scope", code="scope")
        return scopes

    def clean_redirect_uris(self):
        from core.oauth import normalize_redirect_uris

        raw = (self.cleaned_data.get("redirect_uris") or "").replace("\r", "\n")
        try:
            return normalize_redirect_uris(
                [line for line in raw.splitlines() if line.strip()]
            )
        except ValueError as exc:
            raise forms.ValidationError(str(exc), code="redirect") from exc

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""

    def page_data(self) -> dict:
        if not self.is_bound:
            return {
                "name": "",
                "client_id": "",
                "is_public": True,
                "scopes": [],
                "redirect_uris": "",
            }
        source = self.data

        def values(name):
            if hasattr(source, "getlist"):
                return source.getlist(name)
            value = source.get(name)
            return list(value) if isinstance(value, (list, tuple)) else ([value] if value else [])

        return {
            "name": (source.get("name") or "").strip(),
            "client_id": (source.get("client_id") or "").strip(),
            "is_public": str(source.get("is_public") or "1") != "0",
            "scopes": [str(v) for v in values("scopes") if str(v)],
            "redirect_uris": source.get("redirect_uris") or "",
        }


class TagRuleForm(forms.Form):
    """归类规则表单：目标解析、阈值收敛与必填条件校验。"""

    rule_id = forms.CharField(required=False)
    target = forms.CharField(required=False)
    platform_target = forms.CharField(required=False)
    type_target = forms.CharField(required=False)
    column_targets = _StringListField(required=False)
    exclusive_group = forms.CharField(required=False)
    keywords = forms.CharField(required=False)
    exclude_keywords = forms.CharField(required=False)
    keyword_scope = forms.CharField(required=False)
    keyword_mode = forms.CharField(required=False)
    min_keyword_hits = forms.CharField(required=False)
    min_sync = forms.CharField(required=False)
    min_scene = forms.CharField(required=False)
    min_lead = forms.CharField(required=False)
    signal_mode = forms.CharField(required=False)
    condition_mode = forms.CharField(required=False)
    priority = forms.CharField(required=False)
    auto_fill = forms.CharField(required=False)
    enabled = forms.CharField(required=False)
    note = forms.CharField(required=False)

    def _resolve_targets(self, data):
        from core import platforms as platform_service

        has_parallel = any(
            name in self.data for name in ("platform_target", "type_target", "column_targets")
        )
        if has_parallel:
            platform_code = (data.get("platform_target") or "").strip()
            platform_row = None
            if platform_code:
                platform = platform_service.resolve_platform(platform_code)
                if platform is None:
                    return None
                platform_row = Platform.objects.filter(pk=platform["code"]).first()
                if platform_row is None:
                    return None
            type_id = to_int(data.get("type_target"), 0)
            type_tag = None
            if type_id:
                type_tag = Tag.objects.filter(pk=type_id, kind=2).first()
                if type_tag is None:
                    return None
            column_tags = []
            seen = set()
            for raw in data.get("column_targets") or []:
                tag_id = to_int(raw, 0)
                if not tag_id or tag_id in seen:
                    continue
                tag = Tag.objects.filter(pk=tag_id, kind=3).first()
                if tag is None:
                    return None
                seen.add(tag_id)
                column_tags.append(tag)
            tags = ([type_tag] if type_tag is not None else []) + column_tags
            return platform_row, tags
        legacy_raw = (data.get("target") or "").strip()
        if not legacy_raw:
            return None
        if legacy_raw.startswith("platform:"):
            platform = platform_service.resolve_platform(legacy_raw.split(":", 1)[1])
            if platform is None:
                return None
            row = Platform.objects.filter(pk=platform["code"]).first()
            return (row, []) if row is not None else None
        if legacy_raw.startswith("tag:"):
            tag_id = to_int(legacy_raw.split(":", 1)[1], 0)
            tag = Tag.objects.filter(pk=tag_id, kind__in=(2, 3)).first()
            return (None, [tag]) if tag is not None else None
        return None

    def clean(self):
        data = super().clean()
        targets = self._resolve_targets(data)
        if targets is None:
            raise forms.ValidationError("规则目标无效，请重新选择平台或标签。", code="target")
        platform_row, target_tags = targets
        if platform_row is None and not target_tags:
            raise forms.ValidationError(
                "请至少选择一个规则目标（平台、类型或专栏标签）。", code="target")
        keywords = (data.get("keywords") or "").strip()
        from core import doc_classify

        keyword_list = doc_classify.split_keywords(keywords)
        min_sync = max(0, min(99, int(to_int(data.get("min_sync"), 0) or 0)))
        min_scene = max(0, min(99, int(to_int(data.get("min_scene"), 0) or 0)))
        min_lead = max(0, min(99, int(to_int(data.get("min_lead"), 0) or 0)))
        if not keyword_list and not (min_sync > 0 or min_scene > 0 or min_lead > 0):
            raise forms.ValidationError(
                "规则至少需要填写关键词，或设置至少一个语义信号阈值。", code="condition")
        data.update({
            "platform_row": platform_row,
            "target_tags": target_tags,
            "keywords_clean": keyword_list,
            "min_keyword_hits": max(1, min(50, int(to_int(data.get("min_keyword_hits"), 1) or 1))),
            "min_sync": min_sync,
            "min_scene": min_scene,
            "min_lead": min_lead,
            "priority": int(to_int(data.get("priority"), 0) or 0),
            "keyword_scope": data.get("keyword_scope")
            if data.get("keyword_scope") in ("both", "title", "content") else "both",
            "keyword_mode": data.get("keyword_mode")
            if data.get("keyword_mode") in ("any", "all") else "any",
            "signal_mode": data.get("signal_mode")
            if data.get("signal_mode") in ("any", "all") else "all",
            "condition_mode": data.get("condition_mode")
            if data.get("condition_mode") in ("any", "all") else "all",
            "exclusive_group": str(data.get("exclusive_group") or "")[:40],
            "keywords": keywords,
            "exclude_keywords": (data.get("exclude_keywords") or "").strip(),
            "note": str(data.get("note") or "")[:120],
        })
        return data

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""

    def build_payload(self) -> tuple[dict, list]:
        data = self.cleaned_data
        platform_row = data["platform_row"]
        target_tags = data["target_tags"]
        payload = {
            "target_kind": (
                TagRule.TARGET_PLATFORM if platform_row is not None
                else TagRule.TARGET_TAG
            ),
            "tag": target_tags[0] if target_tags else None,
            "platform": platform_row,
            "exclusive_group": data["exclusive_group"],
            "keywords": data["keywords"],
            "exclude_keywords": data["exclude_keywords"],
            "keyword_scope": data["keyword_scope"],
            "keyword_mode": data["keyword_mode"],
            "min_keyword_hits": data["min_keyword_hits"],
            "min_sync": data["min_sync"],
            "min_scene": data["min_scene"],
            "min_lead": data["min_lead"],
            "signal_mode": data["signal_mode"],
            "condition_mode": data["condition_mode"],
            "priority": data["priority"],
            "auto_fill": str(data.get("auto_fill") or "").strip() in ("1", "on", "true", "True"),
            "enabled": str(data.get("enabled") or "").strip() in ("1", "on", "true", "True"),
            "note": data["note"],
        }
        return payload, target_tags


class LoginForm(forms.Form):
    """登录表单：字段清洗；限速与认证流程仍由视图/认证后端处理。"""

    username = forms.CharField(required=False)
    password = forms.CharField(required=False)
    next = forms.CharField(required=False)

    def clean_username(self):
        return (self.cleaned_data.get("username") or "").strip()


_REGISTER_KEYS = ("name", "pass", "pass2", "sq_q", "sq_q_custom", "sq_a")


def _blank_register_form() -> dict:
    return {key: "" for key in _REGISTER_KEYS}


class RegisterForm(forms.Form):
    """自助注册表单：用户名、口令与可选密保问题校验。"""

    name = forms.CharField(required=False)
    pass2 = forms.CharField(required=False)
    sq_q = forms.CharField(required=False)
    sq_q_custom = forms.CharField(required=False)
    sq_a = forms.CharField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # `pass` 是 Python 关键字，作为动态字段挂在实例字段表上。
        self.fields["pass"] = forms.CharField(required=False)

    def clean_name(self):
        return (self.cleaned_data.get("name") or "").strip()

    def clean_sq_q(self):
        return (self.cleaned_data.get("sq_q") or "").strip()

    def clean_sq_q_custom(self):
        return (self.cleaned_data.get("sq_q_custom") or "").strip()

    def clean_sq_a(self):
        return (self.cleaned_data.get("sq_a") or "").strip()

    def clean(self):
        data = super().clean()
        name = data.get("name") or ""
        first = data.get("pass") or ""
        second = data.get("pass2") or ""
        sq_q = data.get("sq_q") or ""
        sq_custom = data.get("sq_q_custom") or ""
        answer = data.get("sq_a") or ""
        question = sq_custom if sq_q == "custom" else sq_q
        error = username_error(name) or password_error(first, second)
        if not error and (question or answer):
            if not question:
                error = "已填写密保答案：请选择或输入密保问题"
            elif not answer:
                error = "已选择密保问题：请填写密保答案"
            elif len(question) < 2 or len(question) > 50:
                error = "密保问题须为 2-50 字"
        if not error and OAUser.objects.filter(username=name).exists():
            error = "该用户名已存在，请换一个或直接登录"
        if error:
            raise forms.ValidationError(error)
        data["question"] = question
        return data

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""

    def page_form(self) -> dict:
        if not self.is_bound:
            return _blank_register_form()
        source = self.data
        return {
            "name": (source.get("name") or "").strip(),
            "pass": source.get("pass") or "",
            "pass2": source.get("pass2") or "",
            "sq_q": (source.get("sq_q") or "").strip(),
            "sq_q_custom": (source.get("sq_q_custom") or "").strip(),
            "sq_a": (source.get("sq_a") or "").strip(),
        }


class FindPassForm(forms.Form):
    """找回密码两步流程的表单字段。"""

    step = forms.CharField(required=False)
    name = forms.CharField(required=False)
    ans = forms.CharField(required=False)
    np1 = forms.CharField(required=False)
    np2 = forms.CharField(required=False)

    def clean_step(self):
        return (self.cleaned_data.get("step") or "").strip()

    def clean_name(self):
        return (self.cleaned_data.get("name") or "").strip()


class MyInfoProfileForm(forms.Form):
    """我的资料：修改用户名/密码需当前密码确认。"""

    user_name = forms.CharField(required=False)
    new_pass = forms.CharField(required=False)
    new_pass2 = forms.CharField(required=False)
    old_pass = forms.CharField(required=False)

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        from core.auth import verify_password

        data = super().clean()
        old_pass = data.get("old_pass") or ""
        new_name = (data.get("user_name") or "").strip()
        new_pass = data.get("new_pass") or ""
        new_pass2 = data.get("new_pass2") or ""
        error = ""
        if not old_pass.strip():
            error = "请输入当前登录密码以确认身份"
        elif not (
            verify_password(old_pass, self.user.password or "")
            or verify_password(old_pass.strip(), self.user.password or "")
        ):
            error = "当前登录密码不正确"
        if not error:
            error = username_error(new_name)
        if not error and new_pass.strip():
            error = password_error(new_pass, new_pass2)
        if not error and OAUser.objects.filter(username=new_name).exclude(pk=self.user.id).exists():
            error = "该用户名已被其他用户占用"
        if error:
            raise forms.ValidationError(error)
        data["user_name"] = new_name
        return data

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


class MyInfoSecurityForm(forms.Form):
    """我的资料：设置密保问题。"""

    sq_q = forms.CharField(required=False)
    sq_q_custom = forms.CharField(required=False)
    sq_a = forms.CharField(required=False)
    old_pass = forms.CharField(required=False)

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        from core.auth import verify_password

        data = super().clean()
        old_pass = data.get("old_pass") or ""
        question = (data.get("sq_q") or "").strip()
        custom = (data.get("sq_q_custom") or "").strip()
        if question == "custom":
            question = custom
        answer = (data.get("sq_a") or "").strip()
        error = ""
        if not old_pass.strip():
            error = "请输入当前登录密码以确认身份"
        elif not (
            verify_password(old_pass, self.user.password or "")
            or verify_password(old_pass.strip(), self.user.password or "")
        ):
            error = "当前登录密码不正确"
        elif not question or not answer:
            error = "密保问题与答案均需填写"
        elif len(question) < 2 or len(question) > 50:
            error = "密保问题须为 2-50 字"
        if error:
            raise forms.ValidationError(error)
        data["question"] = question
        data["answer"] = answer
        return data

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


class MyInfoThemeForm(forms.Form):
    theme = forms.CharField(required=False)

    def clean_theme(self):
        from core import themes

        choice = (self.cleaned_data.get("theme") or "").strip()
        if choice and not themes.valid(choice):
            raise forms.ValidationError("配色无效")
        return choice


_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


class ScoreSaveForm(forms.Form):
    """计分保存表单：规范月份、解析稿件/记者对，并读取动态分数字段。"""

    m = forms.CharField(required=False)
    pairs = forms.CharField(required=False)

    def clean_m(self):
        value = (self.cleaned_data.get("m") or "").strip()
        if _MONTH_RE.match(value):
            return value
        today = date.today()
        return "%04d-%02d" % (today.year, today.month)

    def clean_pairs(self):
        posted: OrderedDict[int, set[int]] = OrderedDict()
        for pair in str(self.cleaned_data.get("pairs") or "").split(","):
            parts = pair.strip().split("_")
            if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
                continue
            doc_id, uid = int(parts[0]), int(parts[1])
            if doc_id > 0 and uid > 0:
                posted.setdefault(doc_id, set()).add(uid)
        return posted

    def score_value(self, doc_id: int, uid: int) -> str:
        name = "s_%d_%d" % (doc_id, uid)
        value = self.data.get(name) if self.is_bound else ""
        return (value or "").strip()


_ROLE_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{1,23}$")


class RoleGroupForm(forms.Form):
    """身份组保存/新建表单。"""

    key = forms.CharField(required=False)
    label = forms.CharField(required=False)
    perm = _StringListField(required=False)

    def __init__(self, *args, creating: bool = False, **kwargs):
        self.creating = creating
        super().__init__(*args, **kwargs)

    def clean_key(self):
        from core import permissions as perms_cat

        raw = (self.cleaned_data.get("key") or "").strip()
        if self.creating:
            key = raw.lower()
            if not _ROLE_KEY_RE.match(key or ""):
                raise forms.ValidationError(
                    "组标识只能用小写字母、数字、下划线或短横线（2–24 位）。")
            from core import rbac

            if rbac.group_exists(key, force=True):
                raise forms.ValidationError("该组标识已存在。")
            return key
        if raw not in perms_cat.DEFAULT_GROUPS and not _ROLE_KEY_RE.match(raw or ""):
            raise forms.ValidationError(
                "组标识只能用小写字母、数字、下划线或短横线（2–24 位）。")
        return raw

    def clean_perm(self):
        from core import permissions as perms_cat

        return [item for item in self.cleaned_data.get("perm") or []
                if item in perms_cat.ALL_PERMS]

    def clean(self):
        data = super().clean()
        key = data.get("key") or ""
        data["label"] = (data.get("label") or "").strip() or key
        return data

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


class RoleDeleteForm(forms.Form):
    key = forms.CharField(required=False)

    def clean_key(self):
        from core import permissions as perms_cat

        key = (self.cleaned_data.get("key") or "").strip()
        if key in perms_cat.DEFAULT_GROUPS:
            raise forms.ValidationError("内置组不能删除，只能调整权限。")
        return key

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


# ---------------------------------------------------------------------------
# 标签挂接 / 清理与重建（core.tags_views）
# ---------------------------------------------------------------------------

SCOPE_DEFAULT_LIMIT = 500
SCOPE_MAX_LIMIT = 100000
SCOPE_DATE_FIELDS = (
    ("submitted_at", "提交时间"),
    ("play_at", "播出日期"),
)
_SCOPE_DATE_FIELD_ALIASES = {"DocData": "submitted_at", "gjdata": "play_at"}
_SCOPE_DATE_FIELD_NAMES = {value for value, _label in SCOPE_DATE_FIELDS}


def _on(raw) -> bool:
    """页面勾选/开关的旧口径：只认 `1` 与 `on`。"""
    return str(raw or "").strip() in ("1", "on")


def norm_scope_date_field(raw) -> str:
    """日期字段参数归一：兼容旧列表页字段名，未知值回落到提交时间。"""
    text = str(raw or "").strip()
    text = _SCOPE_DATE_FIELD_ALIASES.get(text, text)
    return text if text in _SCOPE_DATE_FIELD_NAMES else "submitted_at"


def normalize_tag_name(raw) -> str:
    """专栏名规范化：去掉用户可能一并粘贴的【】，保留内部空格。"""
    text = (raw or "").strip().replace("【", "").replace("】", "").strip()
    return text[:50]


class TagScopeForm(forms.Form):
    """挂接/清理共用的数量上限与日期范围。"""

    limit = forms.CharField(required=False)
    date_field = forms.CharField(required=False)
    date_from = forms.CharField(required=False)
    date_to = forms.CharField(required=False)
    include_deleted = forms.CharField(required=False)

    def __init__(self, *args, default_limit: int = SCOPE_DEFAULT_LIMIT, **kwargs):
        self.default_limit = default_limit
        super().__init__(*args, **kwargs)

    def clean_limit(self):
        raw = (self.cleaned_data.get("limit") or "").strip()
        if raw == "":
            raw = str(self.default_limit) if self.default_limit else ""
        limit = max(0, to_int(raw, 0))
        return min(limit, SCOPE_MAX_LIMIT)

    def clean_date_field(self):
        return norm_scope_date_field(self.cleaned_data.get("date_field"))

    def clean_date_from(self):
        return parse_date(self.cleaned_data.get("date_from"))

    def clean_date_to(self):
        return parse_date(self.cleaned_data.get("date_to"))

    def clean_include_deleted(self):
        return _on(self.cleaned_data.get("include_deleted"))

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and start > end:
            data["date_from"], data["date_to"] = end, start
        return data

    def scope(self) -> dict:
        data = self.cleaned_data
        start, end = data.get("date_from"), data.get("date_to")
        return {
            "limit": int(data.get("limit") or 0),
            "date_field": data.get("date_field") or "submitted_at",
            "date_from": start.strftime("%Y-%m-%d") if start else "",
            "date_to": end.strftime("%Y-%m-%d") if end else "",
            "include_deleted": bool(data.get("include_deleted")),
        }


class TagCleanupForm(TagScopeForm):
    """统一清理与重建表单：动作、清理选项与范围。"""

    action = forms.CharField(required=False)
    clear_type = forms.CharField(required=False)
    clear_columns = forms.CharField(required=False)
    reset_platform = forms.CharField(required=False)
    rebuild = forms.CharField(required=False)

    def clean_action(self):
        return (self.cleaned_data.get("action") or "").strip()

    def clean_clear_type(self):
        return _on(self.cleaned_data.get("clear_type"))

    def clean_clear_columns(self):
        return _on(self.cleaned_data.get("clear_columns"))

    def clean_reset_platform(self):
        return _on(self.cleaned_data.get("reset_platform"))

    def clean_rebuild(self):
        return _on(self.cleaned_data.get("rebuild"))

    def options(self) -> dict:
        data = self.cleaned_data
        return {
            "clear_type": bool(data.get("clear_type")),
            "clear_columns": bool(data.get("clear_columns")),
            "reset_platform": bool(data.get("reset_platform")),
            "rebuild": bool(data.get("rebuild")),
            "include_deleted": bool(data.get("include_deleted")),
        }


# ---------------------------------------------------------------------------
# 稿件批量操作与归档筛选（core.docs_list）
# ---------------------------------------------------------------------------

def _safe_next_url(raw) -> str:
    next_url = raw or "/docs/"
    if not (next_url.startswith("/docs/") or next_url.startswith("/search/")):
        return "/docs/"
    return next_url


class DocsBatchTagForm(forms.Form):
    """批量挂接标签/平台。"""

    ids = _StringListField(required=False)
    tagid = forms.CharField(required=False)
    platform = forms.CharField(required=False)
    next = forms.CharField(required=False)

    def clean_ids(self):
        return parse_ids(self.cleaned_data.get("ids") or [])

    def clean_tagid(self):
        return to_int(self.cleaned_data.get("tagid"), 0)

    def clean_platform(self):
        return (self.cleaned_data.get("platform") or "").strip()

    def clean_next(self):
        return _safe_next_url(self.cleaned_data.get("next"))


class DocsBatchClassifyApplyForm(forms.Form):
    """批量归类应用：稿件范围、写回开关与返回地址。"""

    ids = _StringListField(required=False)
    next = forms.CharField(required=False)
    apply_platform = forms.CharField(required=False)
    apply_type = forms.CharField(required=False)
    apply_columns = forms.CharField(required=False)
    fill_type_only = forms.CharField(required=False)

    def clean_ids(self):
        return parse_ids(self.cleaned_data.get("ids") or [])

    def clean_next(self):
        return _safe_next_url(self.cleaned_data.get("next"))

    def clean_apply_platform(self):
        return _on(self.cleaned_data.get("apply_platform"))

    def clean_apply_type(self):
        return _on(self.cleaned_data.get("apply_type"))

    def clean_apply_columns(self):
        return _on(self.cleaned_data.get("apply_columns"))

    def clean_fill_type_only(self):
        return _on(self.cleaned_data.get("fill_type_only"))


class DocsIdsForm(forms.Form):
    """批量操作的稿件 id 列表：去重、数量上限与空选择提示。"""

    ids = _StringListField(required=False)

    def __init__(self, *args, max_count: int = 0, **kwargs):
        self.max_count = max_count
        super().__init__(*args, **kwargs)

    def clean_ids(self):
        ids = parse_ids(self.cleaned_data.get("ids") or [])
        if not ids:
            raise forms.ValidationError("请先勾选稿件", code="empty")
        if self.max_count and len(ids) > self.max_count:
            raise forms.ValidationError(
                "一次最多处理 %d 篇，请缩小选择范围" % self.max_count, code="max")
        return ids

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


class ArchiveFilterForm(forms.Form):
    """存储池归档条件：记者多选与播出日期范围二选一。"""

    mode = forms.CharField(required=False)
    reporters = _StringListField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # `from` 是 Python 关键字，作为动态字段挂在实例字段表上。
        self.fields["from"] = forms.CharField(required=False)
        self.fields["to"] = forms.CharField(required=False)

    def clean_mode(self):
        return "date" if (self.cleaned_data.get("mode") or "") == "date" else "reporter"

    def clean_reporters(self):
        values: list[int] = []
        for raw in self.cleaned_data.get("reporters") or []:
            value = to_int(raw, 0)
            if value:
                values.append(value)
        return values

    def clean_from(self):
        return (self.cleaned_data.get("from") or "").strip()

    def clean_to(self):
        return (self.cleaned_data.get("to") or "").strip()

    def result(self) -> tuple:
        """返回 (mode, Q 或 None, 描述文案)，与旧 `_archive_filters` 一致。"""
        mode = self.cleaned_data.get("mode") or "reporter"
        if mode == "reporter":
            ids = self.cleaned_data.get("reporters") or []
            if not ids:
                return mode, None, "未选择记者"
            names = list(
                OAUser.objects.filter(id__in=ids).values_list("username", flat=True)
            )
            desc = "记者：%s" % (
                "、".join(n or "#%d" % i for n, i in zip(names, ids)) or str(ids))
            return mode, Q(reporter_id__in=ids), desc
        start_text = self.cleaned_data.get("from") or ""
        end_text = self.cleaned_data.get("to") or ""
        if not start_text and not end_text:
            return mode, None, "未填写日期范围"
        query = Q()
        desc = "播出日期："
        if start_text:
            start = parse_date(start_text)
            if start is None:
                return mode, None, "起始日期格式不正确（应 YYYY-MM-DD）"
            query &= Q(play_at__gte=start)
            desc += start_text + " 起"
        if end_text:
            end = parse_date(end_text)
            if end is None:
                return mode, None, "结束日期格式不正确（应 YYYY-MM-DD）"
            query &= Q(play_at__lt=end + timedelta(days=1))
            desc += (" ~ " if start_text else "") + end_text + " 止"
        return mode, query, desc

    def reporter_ids(self) -> list[int]:
        if (self.cleaned_data.get("mode") or "reporter") == "reporter":
            return list(self.cleaned_data.get("reporters") or [])
        return []

    def date_range(self) -> tuple:
        if (self.cleaned_data.get("mode") or "reporter") != "date":
            return None, None
        return (
            parse_date(self.cleaned_data.get("from")),
            parse_date(self.cleaned_data.get("to")),
        )


class ArchiveApplyForm(ArchiveFilterForm):
    """存储池动作表单：动作、开关与归档条件。"""

    action = forms.CharField(required=False)
    on = forms.CharField(required=False)

    def clean_action(self):
        return (self.cleaned_data.get("action") or "").strip()

    def clean_on(self):
        return (self.cleaned_data.get("on") or "").strip()


# ---------------------------------------------------------------------------
# 串联单编排与打印校订（core.rd_edit / core.rd_output / core.docform_output）
# ---------------------------------------------------------------------------

class RundownMetaForm(forms.Form):
    """串联单整单字段：标题必填，栏目/备注截断，状态/负责人可选更新。"""

    title = forms.CharField(required=False)
    colname = forms.CharField(required=False)
    remark = forms.CharField(required=False)
    template_code = forms.CharField(required=False)
    status = forms.CharField(required=False)
    owner_id = forms.CharField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.has_template_code = self.is_bound and "template_code" in self.data
        self.has_status = self.is_bound and "status" in self.data
        self.has_owner_id = self.is_bound and "owner_id" in self.data

    def clean_title(self):
        title = (self.cleaned_data.get("title") or "").strip()[:100]
        if not title:
            raise forms.ValidationError("标题不能为空", code="title")
        return title

    def clean_colname(self):
        return (self.cleaned_data.get("colname") or "").strip()[:50]

    def clean_remark(self):
        return (self.cleaned_data.get("remark") or "").strip()[:255]

    def clean_template_code(self):
        from core import rd_templates

        return rd_templates.valid_profile_code(self.cleaned_data.get("template_code"))

    def clean_status(self):
        value = to_int(self.cleaned_data.get("status"), 0)
        return value if value in (0, 1, 2, 3, 4) else 0

    def clean_owner_id(self):
        from core.models import OAUser

        raw = to_int(self.cleaned_data.get("owner_id"), 0)
        owner = OAUser.objects.filter(pk=raw).first() if raw > 0 else None
        self.cleaned_data["owner"] = owner
        return owner.id if owner is not None else 0


class RundownItemForm(forms.Form):
    """串联单条目字段：时长归一、空白标题兜底与按字段截断。

    `names` 用于整单保存时的 `rn_<id>_<suffix>` 动态字段名映射；
    栏目属于整单，不再作为条目字段。
    """

    title = forms.CharField(required=False)
    reporter = forms.CharField(required=False)
    duration = forms.CharField(required=False)
    source = forms.CharField(required=False)
    remark = forms.CharField(required=False)

    def __init__(self, data=None, *, names: dict | None = None, **kwargs):
        if names and data is not None:
            data = {field: data.get(post_name, "") for field, post_name in names.items()}
        super().__init__(data=data, **kwargs)

    def clean_title(self):
        return (self.cleaned_data.get("title") or "").strip()[:200] or "（未命名）"

    def clean_reporter(self):
        return (self.cleaned_data.get("reporter") or "").strip()[:100]

    def clean_duration(self):
        from core.rd_common import _duration_norm

        return _duration_norm(self.cleaned_data.get("duration"))[:20]

    def clean_source(self):
        return (self.cleaned_data.get("source") or "").strip()[:100]

    def clean_remark(self):
        return (self.cleaned_data.get("remark") or "").strip()[:255]


class RundownAddDocForm(forms.Form):
    doc_id = forms.CharField(required=False)

    def clean_doc_id(self):
        doc_id = to_int(self.cleaned_data.get("doc_id"), 0)
        if doc_id <= 0:
            raise forms.ValidationError("未指定稿件", code="doc")
        return doc_id

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


class RundownSaveItemsForm(forms.Form):
    """整单条目保存：解析行顺序并按动态字段名构造行表单。"""

    rowOrder = forms.CharField(required=False)

    _ITEM_FIELDS = (
        ("title", "title"),
        ("rep", "reporter"),
        ("dur", "duration"),
        ("src", "source"),
        ("rem", "remark"),
    )

    def clean_rowOrder(self):
        order: list[int] = []
        for chunk in (self.cleaned_data.get("rowOrder") or "").split(","):
            value = to_int(chunk, 0)
            if value > 0:
                order.append(value)
        return order

    def item_form(self, item_id: int) -> RundownItemForm:
        names = {field: f"rn_{item_id}_{suffix}" for suffix, field in self._ITEM_FIELDS}
        return RundownItemForm(self.data, names=names)


class _CleanTextField(forms.CharField):
    """打印校订文本字段：按 `clean_value` 清洗空白/控制字符并截断。"""

    def __init__(self, limit: int, **kwargs):
        self.limit = limit
        super().__init__(required=False, **kwargs)

    def to_python(self, value):
        from core.print_corrections import clean_value

        return clean_value(value, self.limit)


class _DurationCleanField(_CleanTextField):
    def to_python(self, value):
        from core.rd_common import _duration_norm

        return _duration_norm(value)[: self.limit]


class RundownOverridesForm(forms.Form):
    """串联单打印校订：只保留页面上真正改动过的字段。"""

    _HEAD_FIELDS = (("title", "md_title"), ("colname", "md_colname"))
    _ITEM_FIELDS = (
        ("col", "colname"),
        ("title", "title"),
        ("rep", "reporter"),
        ("dur", "duration"),
        ("src", "source"),
        ("rem", "remark"),
    )

    def __init__(self, data=None, *, rundown=None, rows=None, **kwargs):
        self.rundown = rundown
        self.rows = list(rows or [])
        super().__init__(data=data, **kwargs)
        for field, name in self._HEAD_FIELDS:
            self.fields[name] = _CleanTextField(RUNDOWN_HEAD_FIELDS[field])
        for row in self.rows:
            for suffix, field in self._ITEM_FIELDS:
                name = f"rn_{row['id']}_{suffix}"
                if field == "duration":
                    self.fields[name] = _DurationCleanField(RUNDOWN_ITEM_FIELDS[field])
                else:
                    self.fields[name] = _CleanTextField(RUNDOWN_ITEM_FIELDS[field])

    def build(self) -> dict:
        self.is_valid()
        head = {}
        for field, name in self._HEAD_FIELDS:
            if not self.is_bound or name not in self.data:
                continue
            value = self.cleaned_data.get(name, "")
            if value != (getattr(self.rundown, field) or ""):
                head[field] = value
        items = {}
        for row in self.rows:
            for suffix, field in self._ITEM_FIELDS:
                name = f"rn_{row['id']}_{suffix}"
                if not self.is_bound or name not in self.data:
                    continue
                value = self.cleaned_data.get(name, "")
                if value != (row[field] or ""):
                    items.setdefault(str(row["id"]), {})[field] = value
        return {"h": head, "i": items}


class DocformOverridesForm(forms.Form):
    """审播单打印校订：按稿件收集 ``f_<id>_<field>`` 白名单字段。"""

    def __init__(self, data=None, *, docs=(), **kwargs):
        self.docs = list(docs or [])
        super().__init__(data=data, **kwargs)
        for doc in self.docs:
            for field, limit in DOCFORM_FIELDS.items():
                self.fields[f"f_{doc.id}_{field}"] = _CleanTextField(limit)

    def raw_fields(self) -> dict:
        self.is_valid()
        raw = {}
        for doc in self.docs:
            fields = {}
            for field in DOCFORM_FIELDS:
                name = f"f_{doc.id}_{field}"
                if self.is_bound and name in self.data:
                    fields[field] = self.cleaned_data.get(name, "")
            if fields:
                raw[str(doc.id)] = fields
        return raw


# ---------------------------------------------------------------------------
# 输出模板与栏目管理（core.template_views / core.column_views）
# ---------------------------------------------------------------------------

_FORM_TYPE_CODE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,19}$")


def _clip_text(value, length: int) -> str:
    return (value or "").strip()[:length]


def _is_one(raw) -> bool:
    return str(raw or "").strip() == "1"


class IdForm(forms.Form):
    """只带一个 `id` 字段的动作表单（删除类型/栏目/令牌等）。"""

    id = forms.CharField(required=False)

    def clean_id(self):
        return to_int(self.cleaned_data.get("id"), 0)


class FormTypeForm(forms.Form):
    """输出方案保存：字段截断、编码/来源校验与默认文案兜底。"""

    id = forms.CharField(required=False)
    name = forms.CharField(required=False)
    code = forms.CharField(required=False)
    source = forms.CharField(required=False)
    title_prefix = forms.CharField(required=False)
    text_head = forms.CharField(required=False)
    text_item = forms.CharField(required=False)
    icon = forms.CharField(required=False)
    sortno = forms.CharField(required=False)
    enabled = forms.CharField(required=False)
    remark = forms.CharField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.row = None

    def clean_id(self):
        return to_int(self.cleaned_data.get("id"), 0)

    def clean_name(self):
        return _clip_text(self.cleaned_data.get("name"), 50)

    def clean_code(self):
        return (self.cleaned_data.get("code") or "").strip().lower()

    def clean_source(self):
        return (self.cleaned_data.get("source") or "").strip()

    def clean_title_prefix(self):
        from core.formtypes import DEFAULT_TITLE_PREFIX

        return _clip_text(self.cleaned_data.get("title_prefix"), 60) or DEFAULT_TITLE_PREFIX

    def clean_text_head(self):
        from core.formtypes import DEFAULT_TEXT_HEAD

        return _clip_text(self.cleaned_data.get("text_head"), 200) or DEFAULT_TEXT_HEAD

    def clean_text_item(self):
        from core.formtypes import DEFAULT_TEXT_ITEM

        return _clip_text(self.cleaned_data.get("text_item"), 120) or DEFAULT_TEXT_ITEM

    def clean_icon(self):
        return _clip_text(self.cleaned_data.get("icon"), 40) or "bi-file-earmark-text"

    def clean_sortno(self):
        return to_int(self.cleaned_data.get("sortno"), 0)

    def clean_enabled(self):
        return _is_one(self.cleaned_data.get("enabled"))

    def clean_remark(self):
        return _clip_text(self.cleaned_data.get("remark"), 255)

    def clean(self):
        from core.formtypes import SOURCES

        data = super().clean()
        if self.errors:
            return data
        row = None
        if data.get("id"):
            row = FormType.objects.filter(pk=data["id"]).first()
        if not data.get("name"):
            raise forms.ValidationError("请填写输出方案名称", code="name")
        if row is None:
            code = data.get("code") or ""
            if not _FORM_TYPE_CODE_RE.match(code):
                raise forms.ValidationError("类型编码格式不正确", code="code")
            if FormType.objects.filter(code=code).exists():
                raise forms.ValidationError("类型编码已被占用。", code="dup")
            if data.get("source") not in SOURCES:
                raise forms.ValidationError("来源无效", code="code")
        self.row = row
        return data

    @property
    def first_error_code(self) -> str:
        for field, errors in self.errors.as_data().items():
            for error in errors:
                if error.code in ("name", "code", "dup"):
                    return error.code
        return ""


class ColumnAddForm(forms.Form):
    """栏目登记：名称截断（输出方案绑定由默认版式页维护）。"""

    name = forms.CharField(required=False)
    template_code = forms.CharField(required=False)

    def clean_name(self):
        return _clip_text(self.cleaned_data.get("name"), 50)

    def clean_template_code(self):
        from core import rd_templates

        return rd_templates.valid_profile_code(self.cleaned_data.get("template_code"))


class ColumnSaveForm(forms.Form):
    """栏目编辑：名称重名检查与排序校验。"""

    id = forms.CharField(required=False)
    name = forms.CharField(required=False)
    sortno = forms.CharField(required=False)
    template_code = forms.CharField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.row = None

    def clean_id(self):
        return to_int(self.cleaned_data.get("id"), 0)

    def clean_name(self):
        return _clip_text(self.cleaned_data.get("name"), 50)

    def clean_sortno(self):
        return to_int(self.cleaned_data.get("sortno"), 0)

    def clean_template_code(self):
        from core import rd_templates

        return rd_templates.valid_profile_code(self.cleaned_data.get("template_code"))

    def clean(self):
        from core.models import RundownCol

        data = super().clean()
        if self.errors:
            return data
        self.row = RundownCol.objects.filter(pk=data.get("id") or 0).first()
        name = data.get("name") or ""
        if (self.row is not None and name
                and RundownCol.objects.filter(name=name).exclude(pk=self.row.pk).exists()):
            raise forms.ValidationError("栏目名称已存在。", code="dup")
        return data

    @property
    def first_error_code(self) -> str:
        for field, errors in self.errors.as_data().items():
            for error in errors:
                if error.code == "dup":
                    return "dup"
        return ""


class TemplateFileForm(forms.Form):
    """模板文件动作（上传/删除/策略/默认/样式）的通用字段清洗。"""

    id = forms.CharField(required=False)
    kind = forms.CharField(required=False)
    fmt = forms.CharField(required=False)
    name = forms.CharField(required=False)
    reserve_policy = forms.CharField(required=False)
    is_default = forms.CharField(required=False)

    def clean_id(self):
        return to_int(self.cleaned_data.get("id"), 0)

    def clean_kind(self):
        return (self.cleaned_data.get("kind") or "").strip()

    def clean_fmt(self):
        return (self.cleaned_data.get("fmt") or "").strip()

    def clean_name(self):
        return _clip_text(self.cleaned_data.get("name"), 50)

    def clean_reserve_policy(self):
        from core.output.templates import norm_reserve_policy

        return norm_reserve_policy(self.cleaned_data.get("reserve_policy"))

    def clean_is_default(self):
        return _is_one(self.cleaned_data.get("is_default"))


class StaticTokenForm(forms.Form):
    """全局静态令牌保存：键格式/系统保留/大括号/重复键校验。"""

    id = forms.CharField(required=False)
    key = forms.CharField(required=False)
    value = forms.CharField(required=False)
    label = forms.CharField(required=False)
    sortno = forms.CharField(required=False)
    enabled = forms.CharField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.token_id = to_int(
            self.data.get("id") if self.is_bound else 0, 0)

    def clean_id(self):
        return to_int(self.cleaned_data.get("id"), 0)

    def clean_key(self):
        from core.output.contracts import TOKEN_KEY_RE, reserved_keys

        key = (self.cleaned_data.get("key") or "").strip()
        if not TOKEN_KEY_RE.match(key):
            raise forms.ValidationError("令牌键格式不正确", code="tokenkey")
        if key in reserved_keys() or key.startswith("i_"):
            raise forms.ValidationError("该令牌键不可自定义", code="tokenscope")
        return key

    def clean_value(self):
        value = (self.cleaned_data.get("value") or "").strip()[:255]
        if "{" in value or "}" in value:
            raise forms.ValidationError("令牌值不可包含大括号", code="tokenbrace")
        return value

    def clean_label(self):
        return _clip_text(self.cleaned_data.get("label"), 50)

    def clean_sortno(self):
        return to_int(self.cleaned_data.get("sortno"), 0)

    def clean_enabled(self):
        return _is_one(self.cleaned_data.get("enabled"))

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        key = data.get("key") or ""
        if StaticToken.objects.filter(key=key).exclude(pk=self.token_id).exists():
            raise forms.ValidationError("该令牌键已被占用。", code="tokendup")
        return data

    @property
    def first_error_code(self) -> str:
        for field, errors in self.errors.as_data().items():
            for error in errors:
                if error.code in ("tokenkey", "tokenscope", "tokenbrace", "tokendup"):
                    return error.code
        return "tokenkey" if self.errors else ""


# ---------------------------------------------------------------------------
# 稿件保存与归类预览（core.docs_edit）
# ---------------------------------------------------------------------------

_REV_DIFF_CLEAN = re.compile(r"[^\t\x1e\x1f\x20-\uffff]")


class DocSaveForm(forms.Form):
    """稿件保存表单：保留旧 POST 字段名，统一做标题/正文/日期/版本清洗。"""

    MAX_EDITOR_CHARS = 2_000_000
    MAX_REV_DIFF_CHARS = 500_000
    MAX_PEOPLE_CHARS = 2_000

    DocTitle = forms.CharField(required=False)
    EditorContent = forms.CharField(required=False, strip=False)
    doctype = forms.CharField(required=False)
    status = forms.CharField(required=False)
    baseVer = forms.CharField(required=False)
    rowVer = forms.CharField(required=False)
    forceVer = forms.CharField(required=False)
    RevDiff = forms.CharField(required=False, strip=False)
    repListCur = forms.CharField(required=False, strip=False)
    repAutoIgnore = forms.CharField(required=False, strip=False)
    mainReporter = forms.CharField(required=False)
    mainReporterTouched = forms.CharField(required=False, strip=False)
    tagid = _StringListField(required=False)
    doctypeTouched = forms.CharField(required=False)

    def clean_DocTitle(self):
        title = (self.cleaned_data.get("DocTitle") or "").strip()
        if len(title) > 200:
            raise forms.ValidationError("标题不能超过 200 字")
        return title

    def clean_EditorContent(self):
        from core import htmlsan

        raw = self.cleaned_data.get("EditorContent") or ""
        if len(raw) > self.MAX_EDITOR_CHARS:
            raise forms.ValidationError("正文过长，请精简后再保存")
        cleaned = htmlsan.clean(raw)
        if len(cleaned) > self.MAX_EDITOR_CHARS:
            raise forms.ValidationError("正文过长，请精简后再保存")
        return cleaned

    def clean_doctype(self):
        return (self.cleaned_data.get("doctype") or "").strip()

    def clean_status(self):
        return (self.cleaned_data.get("status") or "").strip()

    def clean_baseVer(self):
        return to_int(self.cleaned_data.get("baseVer"), 0)

    def clean_rowVer(self):
        return to_int(self.cleaned_data.get("rowVer"), 0)

    def clean_forceVer(self):
        return to_int(self.cleaned_data.get("forceVer"), 0)

    def clean_RevDiff(self):
        raw = self.cleaned_data.get("RevDiff") or ""
        if len(raw) > self.MAX_REV_DIFF_CHARS:
            raise forms.ValidationError("修改差异数据过长")
        cleaned = _REV_DIFF_CLEAN.sub("", raw)
        if len(cleaned) > self.MAX_REV_DIFF_CHARS:
            raise forms.ValidationError("修改差异数据过长")
        return cleaned

    def clean_repListCur(self):
        value = self.cleaned_data.get("repListCur") or ""
        if len(value) > self.MAX_PEOPLE_CHARS:
            raise forms.ValidationError("作者清单数据过长")
        return value

    def clean_repAutoIgnore(self):
        value = self.cleaned_data.get("repAutoIgnore") or ""
        if len(value) > self.MAX_PEOPLE_CHARS:
            raise forms.ValidationError("作者忽略清单数据过长")
        return value

    def clean_mainReporter(self):
        return to_int(self.cleaned_data.get("mainReporter"), 0)

    def clean_doctypeTouched(self):
        return (self.cleaned_data.get("doctypeTouched") or "").strip() == "1"

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""


class DocClassifyPreviewForm(forms.Form):
    """编辑页草稿归类预览：标题去空白、正文清洗。"""

    MAX_EDITOR_CHARS = DocSaveForm.MAX_EDITOR_CHARS

    title = forms.CharField(required=False)
    content = forms.CharField(required=False, strip=False)
    main = forms.IntegerField(required=False, min_value=0)

    def clean_title(self):
        title = (self.cleaned_data.get("title") or "").strip()
        if len(title) > 200:
            raise forms.ValidationError("标题不能超过 200 字")
        return title

    def clean_content(self):
        from core import htmlsan

        raw = self.cleaned_data.get("content") or ""
        if len(raw) > self.MAX_EDITOR_CHARS:
            raise forms.ValidationError("正文过长，请精简后再试")
        cleaned = htmlsan.clean(raw)
        if len(cleaned) > self.MAX_EDITOR_CHARS:
            raise forms.ValidationError("正文过长，请精简后再试")
        return cleaned

    @property
    def first_error(self) -> str:
        for messages in self.errors.values():
            if messages:
                return messages[0]
        return ""
