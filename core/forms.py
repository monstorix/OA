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
from core.models import OAUser


class UserCreateForm(forms.Form):
    """新建账号。

    `groups` 由视图传入（身份组列表），用于校验 `group` 是否合法——
    避免 Form 直接依赖 rbac 配置，保持可测试性。
    """

    # 空值文案要与迁移前的页面一致（Django 默认是「这个字段是必填项。」）
    username = forms.CharField(error_messages={"required": "用户名不能为空"})
    password = forms.CharField(error_messages={"required": "密码必须为 8-64 位"})
    password2 = forms.CharField(error_messages={"required": "两次输入的密码不一致"})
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
