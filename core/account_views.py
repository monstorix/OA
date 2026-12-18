"""账号自助：记者注册、密保找回、我的资料（对应旧站 register/findpass/myinfo）。

业务口径沿用旧站（自助注册固定记者、密码 6-32 位、密保答案归一化后 MD5
存储以便与旧站互认）；实现使用 Django ORM / 会话 / CSRF，不再手拼 SQL。
"""

from __future__ import annotations

import hashlib
import hmac

from django.contrib.auth import update_session_auth_hash
from django.db import IntegrityError
from django.db.models import F
from django.shortcuts import redirect, render

from core.auth import hash_password, verify_password
from core import rbac, themes
from core.decorators import role_required
from core.models import OAUser
from core.common import password_error, username_error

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
    return hashlib.md5(norm_answer(raw).encode("utf-8")).hexdigest().upper()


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
        form = {
            "name": (request.POST.get("name") or "").strip(),
            "pass": request.POST.get("pass") or "",
            "pass2": request.POST.get("pass2") or "",
            "sq_q": (request.POST.get("sq_q") or "").strip(),
            "sq_q_custom": (request.POST.get("sq_q_custom") or "").strip(),
            "sq_a": (request.POST.get("sq_a") or "").strip(),
        }
        question = form["sq_q_custom"] if form["sq_q"] == "custom" else form["sq_q"]
        error = username_error(form["name"]) or password_error(form["pass"], form["pass2"])
        if not error and (question or form["sq_a"]):
            if not question:
                error = "已填写密保答案：请选择或输入密保问题"
            elif not form["sq_a"]:
                error = "已选择密保问题：请填写密保答案"
            elif len(question) < 2 or len(question) > 50:
                error = "密保问题须为 2-50 字"
        if not error and OAUser.objects.filter(username=form["name"]).exists():
            error = "该用户名已存在，请换一个或直接登录"
        if not error:
            try:
                user = OAUser.objects.create(
                    username=form["name"],
                    password=hash_password(form["pass"].strip()),
                    security_question=question or None,
                    security_answer=answer_hash(form["sq_a"]) if question else None,
                )
            except IntegrityError:
                error = "该用户名已存在，请换一个或直接登录"
            else:
                rbac.set_user_group(user.id, "reporter")
                success = f"注册成功！账号「{form['name']}」已创建（记者身份组），请使用该用户名登录。"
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
    tries = int(request.session.get("fp_tries") or 0)
    question = ""
    username = ""

    if request.method == "POST":
        step = (request.POST.get("step") or "").strip()
        if step == "1":
            name = (request.POST.get("name") or "").strip()
            request.session.pop("fp_uid", None)
            request.session.pop("fp_tries", None)
            uid = None
            user = OAUser.objects.filter(username=name).first() if name else None
            if user is None or not (user.security_question or "").strip() or not (user.security_answer or "").strip():
                message = "该用户名不存在，或尚未设置密保问题（未设置时请联系管理员重置密码）"
            else:
                request.session["fp_uid"] = user.id
                request.session["fp_tries"] = 0
                uid = user.id
                tries = 0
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
                    answer = request.POST.get("ans") or ""
                    new1 = request.POST.get("np1") or ""
                    new2 = request.POST.get("np2") or ""
                    if not hmac.compare_digest(answer_hash(answer), (user.security_answer or "").upper()):
                        tries += 1
                        if tries >= 5:
                            request.session.pop("fp_uid", None)
                            request.session.pop("fp_tries", None)
                            uid = None
                            message = "密保答案连续错误 5 次，已返回第一步；可直接重试或联系管理员"
                        else:
                            request.session["fp_tries"] = tries
                            message = f"密保答案不正确（还可尝试 {5 - tries} 次）"
                    else:
                        # 局部赋值会遮蔽导入的同名函数（UnboundLocalError），必须换名
                        pwd_err = password_error(new1, new2)
                        if pwd_err:
                            message = pwd_err.replace(
                                "两次输入的密码", "两次输入的新密码"
                            ).replace("密码必须", "新密码必须")
                        else:
                            OAUser.objects.filter(pk=uid).update(
                                password=hash_password(new1.strip()),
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
    return render(
        request,
        "account/findpass.html",
        {
            "message": message,
            "success": success,
            "step": 2 if uid else 1,
            "username": username,
            "question": question,
            "tries_left": max(0, 5 - tries),
        },
    )


@role_required()
def myinfo_view(request):
    user = OAUser.objects.filter(pk=request.user.id).first()
    if user is None:
        return redirect("login")
    message = ""
    danger = False

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        old_pass = request.POST.get("old_pass") or ""
        if action == "profile":
            new_name = (request.POST.get("user_name") or "").strip()
            new_pass = request.POST.get("new_pass") or ""
            new_pass2 = request.POST.get("new_pass2") or ""
            if not old_pass.strip():
                message, danger = "请输入当前登录密码以确认身份", True
            elif not (verify_password(old_pass, user.password or "") or verify_password(old_pass.strip(), user.password or "")):
                message, danger = "当前登录密码不正确", True
            else:
                error = username_error(new_name)
                if not error and new_pass.strip():
                    error = password_error(new_pass, new_pass2)
                if not error and OAUser.objects.filter(username=new_name).exclude(pk=user.id).exists():
                    error = "该用户名已被其他用户占用"
                if error:
                    message, danger = error, True
                else:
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
        elif action == "sq":
            question = (request.POST.get("sq_q") or "").strip()
            custom = (request.POST.get("sq_q_custom") or "").strip()
            if question == "custom":
                question = custom
            answer = (request.POST.get("sq_a") or "").strip()
            if not old_pass.strip():
                message, danger = "请输入当前登录密码以确认身份", True
            elif not (verify_password(old_pass, user.password or "") or verify_password(old_pass.strip(), user.password or "")):
                message, danger = "当前登录密码不正确", True
            elif not question or not answer:
                message, danger = "密保问题与答案均需填写", True
            elif len(question) < 2 or len(question) > 50:
                message, danger = "密保问题须为 2-50 字", True
            else:
                OAUser.objects.filter(pk=user.id).update(
                    security_question=question, security_answer=answer_hash(answer)
                )
                user = OAUser.objects.get(pk=user.id)
                message = "密保问题已保存"
        elif action == "theme":
            choice = (request.POST.get("theme") or "").strip()
            if choice and not themes.valid(choice):
                message, danger = "配色无效", True
            else:
                themes.set_user_choice(user.id, choice)
                message = (
                    "已恢复为站点配色" if not choice
                    else "界面配色已切换为「%s」" % themes.theme(choice)["label"]
                )

    return render(
        request,
        "account/myinfo.html",
        {
            "user_obj": user,
            "sec_set": bool((user.security_question or "").strip() and (user.security_answer or "").strip()),
            "theme_choice": themes.user_choice(user.id),
            "theme_options": themes.options(),
            "message": message,
            "danger": danger,
            "sec_presets": SEC_PRESETS,
        },
    )
