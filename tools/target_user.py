"""验收脚本的管理员会话解析。

生产库的管理员 ID 通常不是 1（开发库恰好是 1）。所有真实浏览器/HTTP 验收脚本
统一用它解析会话账号：优先 `REGRESS_UID` / `OA_TEST_UID`，否则自动找 admin 组，
再退到有 `roles.manage` 的账号。写死 uid=1 会让整批页面 302 到登录页。
"""

from __future__ import annotations

import os


def admin_uid() -> int:
    from core import rbac
    from core.models import OAUser

    for key in ("REGRESS_UID", "OA_TEST_UID"):
        raw = os.environ.get(key, "").strip()
        if raw.isdigit():
            uid = int(raw)
            if not OAUser.objects.filter(pk=uid).exists():
                raise RuntimeError("%s=%s 不存在，请填管理员账号 ID" % (key, raw))
            return uid

    users = list(OAUser.objects.order_by("id"))
    for user in users:
        if rbac.group_key_for(user) == "admin":
            return int(user.id)
    for user in users:
        if rbac.has_perm(user, "roles.manage"):
            return int(user.id)
    if not users:
        raise RuntimeError("数据库没有账号，无法创建验收会话")
    return int(users[0].id)
