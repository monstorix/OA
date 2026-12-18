"""Django Forms 试点：只覆盖「用户管理」的新建表单。

背景：项目目前没有使用任何 Django Form，POST 解析与校验全部手写。全量重写风险高
（表单交互定制多、错误文案要与既有页面一致），因此先在这一页试点，验证：
  1. 校验逻辑可以从视图里抽出来（`clean_*` / `clean`）；
  2. 错误文案与原来一致（同一批 `common.username_error/password_error`）；
  3. 模板不需要改（字段名保持不变，视图仍传 `form` 字典回填）。

试点的价值在于模式：后续若推广，只需按本文件的写法逐个页面迁移。
"""

from __future__ import annotations

from django import forms

from core.common import password_error, username_error
from core.models import OAUser, Tag
from core.tagconfig import tag_color


class UserCreateForm(forms.Form):
    """新建账号。

    `groups` 由视图传入（身份组列表），用于校验 `group` 是否合法——
    避免 Form 直接依赖 rbac 配置，保持可测试性。
    """

    # 空值文案要与迁移前的页面一致（Django 默认是「这个字段是必填项。」）
    username = forms.CharField(error_messages={"required": "用户名不能为空"})
    password = forms.CharField(error_messages={"required": "密码必须为 6-32 位"})
    password2 = forms.CharField(error_messages={"required": "请再次输入密码"})
    group = forms.CharField(error_messages={"required": "身份组无效"})

    def __init__(self, *args, groups=None, **kwargs):
        self.groups = groups or []
        super().__init__(*args, **kwargs)

    def clean_username(self):
        name = (self.cleaned_data.get("username") or "").strip()
        error = username_error(name)
        if error:
            raise forms.ValidationError(error)
        if OAUser.objects.filter(username=name).exists():
            raise forms.ValidationError("该用户名已存在，请换一个")
        return name

    def clean_group(self):
        key = (self.cleaned_data.get("group") or "").strip()
        if key not in {item["key"] for item in self.groups}:
            raise forms.ValidationError("身份组无效")
        return key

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


class UserEditForm(forms.Form):
    """编辑账号：用户名/身份组/可选改密（Forms 试点第二页）。"""

    username = forms.CharField(required=False)
    group = forms.CharField(required=False)
    password = forms.CharField(required=False)
    password2 = forms.CharField(required=False)

    def __init__(self, *args, groups=None, target=None, is_self=False,
                 current_group="", admin_count_without_target=0,
                 role_capable_groups=(), **kwargs):
        self.groups = groups or []
        self.target = target
        self.is_self = is_self
        self.current_group = current_group
        self.admin_count_without_target = admin_count_without_target
        self.role_capable_groups = set(role_capable_groups)
        super().__init__(*args, **kwargs)

    def clean(self):
        data = super().clean()
        group = (data.get("group") or "").strip()
        if group not in {item["key"] for item in self.groups}:
            raise forms.ValidationError("身份组无效")
        if self.is_self and group not in self.role_capable_groups:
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
        if (self.current_group in self.role_capable_groups
                and group not in self.role_capable_groups
                and self.admin_count_without_target <= 0):
            raise forms.ValidationError("至少保留一名能管理权限的账号")
        data["username"] = name
        data["group"] = group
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

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("标签名称不能为空", code="name")
        if len(name) > 50:
            raise forms.ValidationError("标签名称不能超过 50 字", code="long")
        existing = Tag.objects.filter(name=name)
        if self.instance.pk:
            existing = existing.exclude(pk=self.instance.pk)
        if existing.exists():
            raise forms.ValidationError("同名标签已存在，请换个名称", code="dup")
        return name

    def clean_color(self):
        return tag_color(self.cleaned_data.get("color"))

    def clean_kind(self):
        return 2 if str(self.cleaned_data.get("kind") or "") == "2" else 3

    @property
    def first_error_code(self) -> str:
        for field, errors in self.errors.as_data().items():
            for error in errors:
                if error.code in ("name", "long", "dup"):
                    return error.code
        return "fail" if self.errors else ""
