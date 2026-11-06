"""迁移数据体检页（薄包装）：权限/HTTP 语义在这一层，业务逻辑在 legacy_migrate。

旧的「数据迁移体检」页面（对应旧站 admin_migrate.asp）曾把结构探测、数据转换、
doc_old 迁入与无主指定全部内联在这里；命令化（`manage.py migratelegacy`）后，
同一套逻辑移入 `core/legacy_migrate.py`，本文件只保留：

- 权限判定（`migrate.run`）与 `require_POST`；
- 与前端 JS 约定的 JSON 字段（ok / migrated / remaining / errors …）；
- 页面渲染所需的模板上下文。

刻意保留旧站的缺陷规避：doc_old 迁入仍是单行事务（见 legacy_migrate.import_old），
本页不再直接拼 SQL。
"""

from __future__ import annotations

from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from core import legacy_migrate, rbac
from core.common import parse_ids
from core.decorators import require_perm, role_required
from core.models import Doc, OAUser


# ---------------------------------------------------------------- 兼容包装
# 模板上下文仍按旧名取值；实现细节见 core/legacy_migrate.py。
def _probe_structure():
    return legacy_migrate.probe_structure()


def _fix_structure(columns: set, tables: set) -> list[str]:
    return legacy_migrate.fix_structure(columns, tables)


def _probe_data() -> dict:
    return legacy_migrate.probe_data()


def _convert_data() -> dict:
    result = legacy_migrate.convert_data()
    return {key: result.get(key, -1) for key in
            ("orphan", "binding", "heal", "reattach", "errors")}


def _old_stats() -> dict:
    return legacy_migrate.old_stats()


def _old_columns() -> set[str]:
    return legacy_migrate.old_columns()


def _cdb(raw):
    return legacy_migrate.legacy_datetime(raw)


# ---------------------------------------------------------------- 页面
@role_required()
def migrate_page(request):
    denied = require_perm(request, "migrate.run", raise_exception=True)
    if denied:
        return denied

    action_result = ""
    convert_result = None
    fix_result = None

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "fixstruct":
            checks, columns, tables = _probe_structure()
            fix_result = _fix_structure(columns, tables)
            action_result = "结构体检与补齐已执行。" if not fix_result else "结构补齐存在失败项。"
        elif action == "convert":
            convert_result = _convert_data()
            action_result = "数据转换已执行。"
        elif action == "docmark":
            Doc.objects.update(type=0)
            Doc.objects.filter(DocTitle__contains="【新媒用稿】").update(type=1)
            action_result = "新媒用稿标记已执行（幂等，可重复运行）。"
        elif action in ("oldmig", "assign"):
            return JsonResponse({"ok": False, "msg": "请求方式不正确"}, status=400)

    checks, columns, tables = _probe_structure()
    data_stats = _probe_data()
    old_stats = _old_stats()
    unassigned = list(
        Doc.objects.filter(Q(Reporter__isnull=True) | Q(Reporter=0)).order_by("id")[:500]
    )
    unassigned_rows = [
        {
            "id": doc.id,
            "title": doc.DocTitle or "",
            "date": doc.DocData.strftime("%Y-%m-%d %H:%M") if doc.DocData else "",
        }
        for doc in unassigned
    ]
    users = [
        {"id": u.id, "username": u.username or "", "group": rbac.label_for(u)}
        for u in OAUser.objects.order_by("id")
    ]

    total_docs = Doc.objects.count()
    newmedia = Doc.objects.filter(type=1).count()
    tag_marked = Doc.objects.filter(DocTitle__contains="【新媒用稿】").count()

    return render(
        request,
        "migrate/index.html",
        {
            "checks": checks,
            "missing_count": sum(1 for item in checks if not item["ok"]),
            "data_stats": data_stats,
            "old_stats": old_stats,
            "unassigned_rows": unassigned_rows,
            "unassigned_count": len(unassigned_rows),
            "users": users,
            "tag_marked": tag_marked,
            "newmedia": newmedia,
            "total_docs": total_docs,
            "convert_result": convert_result,
            "fix_result": fix_result,
            "action_result": action_result,
        },
    )


# ---------------------------------------------------------------- 旧库迁入
@require_POST
@role_required()
def migrate_oldmig(request):
    if not rbac.has_perm(request.user, "migrate.run"):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    _, _, tables = _probe_structure()
    if "doc_old" not in tables:
        return JsonResponse({"ok": False, "msg": "doc_old 表不存在"}, status=400)
    if (request.POST.get("go") or "") != "1":
        return JsonResponse({"ok": False, "msg": "请求无效"}, status=400)

    # 页面路径保留老库兼容：台账表缺失时补建；CLI 路径不执行 DDL。
    result = legacy_migrate.import_old(batch=200, ensure_map_table=True)
    if not result.get("ok"):
        status = {
            "doc_old_missing": 400,
            "columns_missing": 400,
            "map_create_failed": 500,
            "map_missing": 500,
        }.get(result.get("error"), 500)
        return JsonResponse({"ok": False, "msg": result.get("msg", "")}, status=status)
    return JsonResponse(
        {"ok": True, "migrated": result["migrated"],
         "remaining": result["remaining"], "errors": result["errors"]},
        json_dumps_params={"ensure_ascii": False},
    )


# ---------------------------------------------------------------- 无主指定
@require_POST
@role_required()
def migrate_assign(request):
    if not rbac.has_perm(request.user, "migrate.run"):
        return JsonResponse({"ok": False, "msg": "无权限"}, status=403)
    docs = parse_ids(request.POST.get("docs") or "")
    users = parse_ids(request.POST.get("users") or "")
    if not docs or not users:
        return JsonResponse({"ok": False, "msg": "未提供有效的稿件或记者清单"})
    result = legacy_migrate.assign_reporters(docs, users)
    if not result["ok"]:
        return JsonResponse({"ok": False, "msg": result["msg"]})
    return JsonResponse(
        {"ok": True, "assigned": result["assigned"], "bound": result["bound"]}
    )
