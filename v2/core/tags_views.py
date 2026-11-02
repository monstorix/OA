"""标签三维：平台标签配置 + 类型/专栏标签管理（对应旧站 tags.asp 的规范子集）。

- 平台标签派生自 doc.type，不是 tags 表行；本模块只维护其显示名与配色。
- 类型标签（kind=2）每稿仅 1 个；专栏标签（kind=3）可多值。
- 写入使用 ORM 与事务；历史遗留的「无效分类」「一稿多类型」提供幂等修复动作。
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.db import IntegrityError, connection, transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render

from core.decorators import role_required
from core.models import Doc, DocTag, SiteSetting, Tag
from core.tagconfig import PALETTE, platform_cfg, tag_color

PAGE_SIZE = 20
EDITOR_ROLES = {"bj", "admin"}


def _is_editor(user) -> bool:
    return getattr(user, "role", "") in EDITOR_ROLES


def _to_int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _redirect(**params):
    return redirect("/tags/?" + urlencode(params) if params else "/tags/")


@role_required()
def tag_list(request):
    user = request.user
    if not _is_editor(user):
        return redirect("/docs/?denied=area")

    kw = (request.GET.get("kw") or "").strip()
    kd = _to_int(request.GET.get("kd"), 0)
    if kd not in (2, 3):
        kd = 0
    page = max(1, _to_int(request.GET.get("page"), 1))

    queryset = Tag.objects.all()
    if kw:
        queryset = queryset.filter(name__icontains=kw)
    if kd:
        queryset = queryset.filter(kind=kd)

    total = queryset.count()
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, total_pages)
    tags = list(queryset.order_by("kind", "id")[(page - 1) * PAGE_SIZE : page * PAGE_SIZE])

    usage: dict[int, int] = {}
    if tags:
        ids = [t.id for t in tags]
        placeholder = ",".join(["%s"] * len(ids))
        with connection.cursor() as cur:
            cur.execute(
                "SELECT tags_id, COUNT(DISTINCT doc_id) FROM doc_tags "
                f"WHERE tags_id IN ({placeholder}) GROUP BY tags_id",
                ids,
            )
            usage = {int(row[0]): int(row[1]) for row in cur.fetchall()}

    rows = [
        {
            "id": tag.id,
            "name": tag.name or "",
            "color": tag_color(tag.color),
            "kind": 2 if _to_int(tag.kind, 3) == 2 else 3,
            "usage": usage.get(tag.id, 0),
        }
        for tag in tags
    ]

    doc_total = Doc.objects.count()
    newmedia = Doc.objects.filter(type=1).count()
    platforms = platform_cfg()

    bad_kind = Tag.objects.exclude(kind__in=(2, 3)).count()
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM ("
            "SELECT dt.doc_id FROM doc_tags dt "
            "INNER JOIN tags t ON t.id = dt.tags_id AND t.kind = 2 "
            "GROUP BY dt.doc_id HAVING COUNT(*) > 1) x"
        )
        multi_type = int(cur.fetchone()[0])

    error_messages = {
        "name": "标签名称不能为空",
        "long": "标签名称不能超过 50 字",
        "dup": "同名标签已存在，请换个名称",
        "missing": "未指定标签",
        "fail": "操作失败，请重试",
    }
    msg = error_messages.get((request.GET.get("err") or "").strip(), "")

    added = (request.GET.get("added") or "").strip()[:50]
    ok_msg = f"标签「{added}」已创建。" if added else ""
    fixed_messages = {
        "kind": "无效分类已归一为「专栏」。",
        "type": "一稿多类型标签已清理（每稿保留最早的一条）。",
        "plat": "平台标签的显示名与配色已保存。",
    }
    ok_msg = ok_msg or fixed_messages.get((request.GET.get("fixed") or "").strip(), "")

    page_base = "?" + urlencode({"kw": kw, "kd": kd}) + "&page=" if (kw or kd) else "?page="

    return render(
        request,
        "tags/list.html",
        {
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "kw": kw,
            "kd": kd,
            "msg": msg,
            "ok_msg": ok_msg,
            "palette": [{"name": name, "value": value} for name, value in PALETTE],
            "platform0_name": platforms[0][0],
            "platform0_color": platforms[0][1],
            "platform0_count": doc_total - newmedia,
            "platform1_name": platforms[1][0],
            "platform1_color": platforms[1][1],
            "platform1_count": newmedia,
            "bad_kind": bad_kind,
            "multi_type": multi_type,
            "page_base": page_base,
        },
    )


@role_required()
def tag_add(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")

    name = (request.POST.get("name") or "").strip()
    color = tag_color(request.POST.get("color"))
    kind = 2 if (request.POST.get("kind") or "") == "2" else 3

    if not name:
        return _redirect(err="name")
    if len(name) > 50:
        return _redirect(err="long")
    if Tag.objects.filter(name=name).exists():
        return _redirect(err="dup")

    try:
        Tag.objects.create(name=name, color=color, kind=kind)
    except IntegrityError:
        return _redirect(err="dup")
    return _redirect(added=name)


@role_required()
def tag_save(request, tag_id: int):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")

    tag = Tag.objects.filter(pk=tag_id).first()
    if tag is None:
        return _redirect(err="missing")
    kw = (request.POST.get("kw") or "").strip()

    name = (request.POST.get("name") or "").strip()
    color = tag_color(request.POST.get("color"))
    kind = 2 if (request.POST.get("kind") or "") == "2" else 3

    if not name:
        return _redirect(err="name", kw=kw)
    if len(name) > 50:
        return _redirect(err="long", kw=kw)
    if Tag.objects.filter(name=name).exclude(pk=tag_id).exists():
        return _redirect(err="dup", kw=kw)

    try:
        Tag.objects.filter(pk=tag_id).update(name=name, color=color, kind=kind)
    except IntegrityError:
        return _redirect(err="dup", kw=kw)
    return _redirect(kw=kw)


@role_required()
def tag_delete(request, tag_id: int):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")

    tag = Tag.objects.filter(pk=tag_id).first()
    if tag is None:
        return _redirect(err="missing")
    kw = (request.POST.get("kw") or "").strip()

    with transaction.atomic():
        DocTag.objects.filter(tags_id=tag_id).delete()
        tag.delete()
    return _redirect(kw=kw)


@role_required()
def tag_kindfix(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")
    Tag.objects.exclude(kind__in=(2, 3)).update(kind=3)
    return _redirect(fixed="kind")


@role_required()
def tag_typefix(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                "SELECT dt.doc_id, MIN(dt.tags_id) FROM doc_tags dt "
                "INNER JOIN tags t ON t.id = dt.tags_id AND t.kind = 2 "
                "GROUP BY dt.doc_id HAVING COUNT(*) > 1"
            )
            rows = cur.fetchall()
            for doc_id, keep_id in rows:
                cur.execute(
                    "DELETE FROM doc_tags WHERE doc_id=%s AND tags_id <> %s "
                    "AND tags_id IN (SELECT id FROM tags WHERE kind = 2)",
                    [int(doc_id), int(keep_id)],
                )
    return _redirect(fixed="type")


@role_required()
def tag_platform_save(request):
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")

    pname0 = (request.POST.get("pname0") or "").strip()[:20] or "标准"
    pname1 = (request.POST.get("pname1") or "").strip()[:20] or "新媒"
    values = {
        "tag_platform_0_name": pname0,
        "tag_platform_0_color": tag_color(request.POST.get("pcolor0")),
        "tag_platform_1_name": pname1,
        "tag_platform_1_color": tag_color(request.POST.get("pcolor1")),
    }
    with transaction.atomic():
        for key, value in values.items():
            SiteSetting.objects.update_or_create(
                setting_key=key, defaults={"setting_value": value}
            )
    return _redirect(fixed="plat")
