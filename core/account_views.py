"""账号自助：记者注册、密保找回、我的资料（对应旧站 register/findpass/myinfo）。

业务口径沿用旧站（自助注册固定记者、密码 8-64 位、密保答案先归一化）；
密保答案改用 Django 口令哈希存储，旧库遗留的 32 位大写 MD5 在验证时兼容，
问对后惰性升级。找回密码的失败计数落库（见 core.login_throttle），重启流程
或清 Cookie 都不会清零。
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime

from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError
from django.db.models import F, Q
from django.shortcuts import redirect, render

from core.auth import hash_password, verify_password
from core import rbac, themes
from core.forms import (
    FindPassForm,
    MyInfoProfileForm,
    MyInfoSecurityForm,
    MyInfoThemeForm,
    RegisterForm,
)
from core.models import OAUser, ApiToken, OAuthGrant
from core.common import password_error
from core.login_throttle import (
    clear_failures,
    client_ip,
    findpass_attempt_limits,
    findpass_key,
    lock_seconds_left,
    record_failure,
    register_key,
    register_max_attempts,
    remaining_attempts,
)

SEC_PRESETS = [
    "您就读的小学全称是什么？",
    "您母亲的名字是什么？",
    "您出生的城市是哪里？",
    "您第一辆自行车的品牌是什么？",
    "您小学班主任的姓名是什么？",
]


def norm_answer(raw: str | None) -> str:
    return (raw or "").lower().strip().replace(" ", "").replace("　", "")


def answer_hash(raw: str | None) -> str:
    """生成新的密保答案哈希（Django 首选算法，带随机盐）。"""
    return hash_password(norm_answer(raw))


def verify_answer(raw: str | None, stored: str | None) -> bool:
    """校验密保答案：兼容旧库遗留的 32 位大写 MD5，其余走 Django hashers。"""
    answer = norm_answer(raw)
    stored = (stored or "").strip()
    if not answer or not stored:
        return False
    if len(stored) == 32 and all(c in "0123456789abcdefABCDEF" for c in stored):
        legacy = hashlib.md5(answer.encode("utf-8")).hexdigest().upper()
        return hmac.compare_digest(legacy, stored.upper())
    try:
        return verify_password(answer, stored)
    except Exception:  # noqa: BLE001 —— 损坏的旧值按验证失败处理
        return False


def _password_matches(raw: str, stored: str | None) -> bool:
    if verify_password(raw, stored or ""):
        return True
    return raw != raw.strip() and verify_password(raw.strip(), stored or "")


def register_view(request):
    if getattr(request.user, "is_authenticated", False):
        return redirect("home")

    error = ""
    success = ""
    form = {"name": "", "pass": "", "pass2": "", "sq_q": "", "sq_q_custom": "", "sq_a": ""}
    if request.method == "POST":
        reg_key = register_key(client_ip(request))
        wait = lock_seconds_left(reg_key)
        if wait > 0:
            error = "注册操作过于频繁，请 %d 秒后再试" % wait
        elif record_failure(reg_key, max_fails=register_max_attempts()) <= 0:
            error = "注册操作过于频繁，请稍后再试"
        else:
            reg_form = RegisterForm(request.POST)
            form = reg_form.page_form()
            if not reg_form.is_valid():
                error = reg_form.first_error
            else:
                data = reg_form.cleaned_data
                question = data["question"]
                try:
                    user = OAUser.objects.create(
                        username=data["name"],
                        password=hash_password(data["pass"].strip()),
                        security_question=question or None,
                        security_answer=answer_hash(data["sq_a"]) if question else None,
                    )
                except IntegrityError:
                    error = "该用户名已存在，请换一个或直接登录"
                else:
                    rbac.set_user_group(user.id, "reporter")
                    success = f"注册成功！账号「{data['name']}」已创建（记者身份组），请使用该用户名登录。"
                    form = {"name": "", "pass": "", "pass2": "", "sq_q": "", "sq_q_custom": "", "sq_a": ""}

    return render(
        request,
        "account/register.html",
        {"error": error, "success": success, "form": form, "sec_presets": SEC_PRESETS},
    )


def findpass_view(request):
    if (request.GET.get("restart") or "") == "1":
        request.session.pop("fp_uid", None)
        request.session.pop("fp_tries", None)
        return redirect("findpass")

    message = ""
    success = False
    uid = request.session.get("fp_uid")
    question = ""
    username = ""
    tries_left = 0

    if request.method == "POST":
        fp_form = FindPassForm(request.POST)
        fp_form.is_valid()
        step = fp_form.cleaned_data.get("step", "")
        if step == "1":
            name = fp_form.cleaned_data.get("name", "")
            request.session.pop("fp_uid", None)
            request.session.pop("fp_tries", None)
            uid = None
            user = OAUser.objects.filter(username=name).first() if name else None
            if user is None or not (user.security_question or "").strip() or not (user.security_answer or "").strip():
                message = "该用户名不存在，或尚未设置密保问题（未设置时请联系管理员重置密码）"
            else:
                request.session["fp_uid"] = user.id
                uid = user.id
        elif step == "2":
            if not uid:
                message = "会话已失效，请重新从第一步开始"
            else:
                user = OAUser.objects.filter(pk=uid).first()
                if user is None or not (user.security_question or "").strip() or not (user.security_answer or "").strip():
                    request.session.pop("fp_uid", None)
                    request.session.pop("fp_tries", None)
                    uid = None
                    message = "账号密保状态已变化，请重新从第一步开始"
                else:
                    answer = fp_form.cleaned_data.get("ans", "")
                    new1 = fp_form.cleaned_data.get("np1", "")
                    new2 = fp_form.cleaned_data.get("np2", "")
                    limits = findpass_attempt_limits(user.username, client_ip(request))
                    wait = max(
                        (lock_seconds_left(k) for k, _limit in limits), default=0
                    )
                    if wait > 0:
                        message = "尝试次数过多，请 %d 秒后再试" % wait
                    elif not verify_answer(answer, user.security_answer):
                        left = None
                        for k, limit in limits:
                            result = record_failure(k, max_fails=limit)
                            if k == findpass_key(user.username):
                                left = result
                        if any(lock_seconds_left(k) > 0 for k, _limit in limits):
                            left = 0
                        if left is None or left <= 0:
                            request.session.pop("fp_uid", None)
                            request.session.pop("fp_tries", None)
                            uid = None
                            message = "密保答案连续错误 5 次，已锁定 5 分钟；请稍后重试或联系管理员"
                        else:
                            message = f"密保答案不正确（还可尝试 {left} 次）"
                    else:
                        clear_failures(*(k for k, _limit in limits))
                        # 局部赋值会遮蔽导入的同名函数（UnboundLocalError），必须换名
                        pwd_err = password_error(new1, new2)
                        if pwd_err:
                            message = pwd_err.replace(
                                "两次输入的密码", "两次输入的新密码"
                            ).replace("密码必须", "新密码必须")
                        else:
                            OAUser.objects.filter(pk=uid).update(
                                password=hash_password(new1.strip()),
                                security_answer=answer_hash(answer),
                                session_version=F("session_version") + 1,
                            )
                            request.session.pop("fp_uid", None)
                            request.session.pop("fp_tries", None)
                            uid = None
                            success = True
                            message = "密码已重置，请使用新密码登录。"

    if uid:
        user = OAUser.objects.filter(pk=uid).first()
        if user is None or not (user.security_question or "").strip():
            request.session.pop("fp_uid", None)
            request.session.pop("fp_tries", None)
            uid = None
        else:
            question = user.security_question or ""
            username = user.username or ""
            tries_left = remaining_attempts(findpass_key(username))
    return render(
        request,
        "account/findpass.html",
        {
            "message": message,
            "success": success,
            "step": 2 if uid else 1,
            "username": username,
            "question": question,
            "tries_left": tries_left,
        },
    )


@login_required
def myinfo_view(request):
    user = OAUser.objects.filter(pk=request.user.id).first()
    if user is None:
        return redirect("login")
    message = ""
    danger = False
    tabs = ("account", "security", "appearance", "access")
    active_tab = (request.GET.get("tab") or "").strip()
    if active_tab not in tabs:
        active_tab = "account"

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "profile":
            active_tab = "account"
            profile_form = MyInfoProfileForm(request.POST, user=user)
            if not profile_form.is_valid():
                message, danger = profile_form.first_error, True
            else:
                data = profile_form.cleaned_data
                new_name = data["user_name"]
                new_pass = data["new_pass"]
                values = {"username": new_name}
                password_changed = bool(new_pass.strip())
                if password_changed:
                    values["password"] = hash_password(new_pass.strip())
                    values["session_version"] = F("session_version") + 1
                try:
                    OAUser.objects.filter(pk=user.id).update(**values)
                except IntegrityError:
                    message, danger = "该用户名已被其他用户占用", True
                else:
                    user = OAUser.objects.get(pk=user.id)
                    request.user = user
                    if password_changed:
                        # 自己的当前会话不因改密被踢；其他设备上的旧会话仍会失效。
                        update_session_auth_hash(request, user)
                    message = "保存成功"
        elif action == "password":
            active_tab = "security"
            new_pass = request.POST.get("new_pass") or ""
            if not new_pass.strip():
                message, danger = "请输入新密码", True
            else:
                # 复用账号资料表单的校验（用户名保持当前值不变）
                password_data = request.POST.copy()
                password_data["user_name"] = user.username
                password_form = MyInfoProfileForm(password_data, user=user)
                if not password_form.is_valid():
                    message, danger = password_form.first_error, True
                else:
                    OAUser.objects.filter(pk=user.id).update(
                        password=hash_password(new_pass.strip()),
                        session_version=F("session_version") + 1,
                    )
                    user = OAUser.objects.get(pk=user.id)
                    request.user = user
                    update_session_auth_hash(request, user)
                    message = "密码已更新，其他设备上的登录会话将失效。"
        elif action == "sq":
            active_tab = "security"
            security_form = MyInfoSecurityForm(request.POST, user=user)
            if not security_form.is_valid():
                message, danger = security_form.first_error, True
            else:
                data = security_form.cleaned_data
                OAUser.objects.filter(pk=user.id).update(
                    security_question=data["question"],
                    security_answer=answer_hash(data["answer"]),
                )
                user = OAUser.objects.get(pk=user.id)
                message = "密保问题已保存"
        elif action == "theme":
            active_tab = "appearance"
            theme_form = MyInfoThemeForm(request.POST)
            if not theme_form.is_valid():
                message, danger = theme_form.first_error, True
            else:
                choice = theme_form.cleaned_data["theme"]
                themes.set_user_choice(user.id, choice)
                message = (
                    "已恢复为站点配色" if not choice
                    else "界面配色已切换为「%s」" % themes.theme(choice)["label"]
                )

    theme_choice = themes.user_choice(user.id)
    theme_label = themes.theme(theme_choice)["label"] if theme_choice else "跟随站点"
    now = datetime.now()
    active_token_count = (
        ApiToken.objects.filter(
            kind=ApiToken.KIND_PAT, user_id=user.id, revoked=False
        )
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        .count()
    )
    active_grant_count = OAuthGrant.objects.filter(
        user_id=user.id, revoked_at__isnull=True
    ).count()
    return render(
        request,
        "account/myinfo.html",
        {
            "user_obj": user,
            "sec_set": bool((user.security_question or "").strip() and (user.security_answer or "").strip()),
            "theme_choice": theme_choice,
            "theme_label": theme_label,
            "theme_options": themes.options(),
            "active_token_count": active_token_count,
            "active_grant_count": active_grant_count,
            "active_tab": active_tab,
            "message": message,
            "danger": danger,
            "sec_presets": SEC_PRESETS,
        },
    )
