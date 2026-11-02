"""标签三维：平台标签配置 + 类型/专栏标签管理（对应旧站 tags.asp 的规范子集）。

- 平台标签派生自 doc.type，不是 tags 表行；本模块只维护其显示名与配色。
- 类型标签（kind=2）每稿仅 1 个；专栏标签（kind=3）可多值。
- 写入使用 ORM 与事务；历史遗留的「无效分类」「一稿多类型」提供幂等修复动作。
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render

from core.decorators import role_required
from core.models import Doc, DocTag, SiteSetting, Tag
from core.tagconfig import PALETTE, platform_cfg, tag_color

SPACE_RE = re.compile(r"\s+")

PAGE_SIZE = 20
EDITOR_ROLES = {"bj", "admin"}


def _is_editor(user) -> bool:
    return getattr(user, "role", "") in EDITOR_ROLES


def _to_int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _redirect(path: str = "/tags/", **params):
    return redirect(f"{path}?{urlencode(params)}" if params else path)


def _normalize_col(raw: str | None) -> str:
    """专栏名规范化：去掉用户可能一并粘贴的【】，保留内部空格。"""
    text = (raw or "").strip().replace("【", "").replace("】", "").strip()
    return text[:50]


def _match_pattern(name: str, mode: str) -> str:
    compact = SPACE_RE.sub("", name or "")
    if not compact:
        return ""
    return f"【{compact}】" if mode != "any" else compact


def _attach_queryset(name: str, mode: str):
    pattern = _match_pattern(name, mode)
    if not pattern:
        return Doc.objects.none(), pattern
    return (
        Doc.objects.filter(
            Q(DocTitlePlain__contains=pattern) | Q(DocPlain__contains=pattern)
        ),
        pattern,
    )


def _palette_options():
    return [{"name": name, "value": value} for name, value in PALETTE]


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

    page_base = "?" + urlencode({"kw": kw, "kd": kd}) + "&page=" if (kw or kd) else "?page="

    return render(
        request,
        "tags/list.html",
        {
            "active_tab": "list",
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "kw": kw,
            "kd": kd,
            "msg": msg,
            "ok_msg": ok_msg,
            "palette": _palette_options(),
            "page_base": page_base,
        },
    )


@role_required()
def tag_maint(request):
    """平台标签显示配置与历史数据一致性维护。"""
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")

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

    fixed_messages = {
        "kind": "无效分类已归一为「专栏」。",
        "type": "一稿多类型标签已清理（每稿保留最早的一条）。",
        "plat": "平台标签的显示名与配色已保存。",
    }
    ok_msg = fixed_messages.get((request.GET.get("fixed") or "").strip(), "")

    return render(
        request,
        "tags/maint.html",
        {
            "active_tab": "maint",
            "ok_msg": ok_msg,
            "palette": _palette_options(),
            "platform0_name": platforms[0][0],
            "platform0_color": platforms[0][1],
            "platform0_count": doc_total - newmedia,
            "platform1_name": platforms[1][0],
            "platform1_color": platforms[1][1],
            "platform1_count": newmedia,
            "bad_kind": bad_kind,
            "multi_type": multi_type,
        },
    )


@role_required()
def tag_attach(request):
    """旧稿专栏标签化：按关键字或【标记】预览匹配，确认后批量挂接。"""
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")

    name = _normalize_col(request.GET.get("name"))
    mode = "any" if (request.GET.get("mode") or "") == "any" else "marker"
    color = tag_color(request.GET.get("color"))
    pattern = _match_pattern(name, mode)

    context = {
        "active_tab": "attach",
        "name": name,
        "mode": mode,
        "color": color,
        "palette": _palette_options(),
        "matched_total": 0,
        "samples": [],
        "existing": None,
        "conflict": "",
    }

    error_messages = {
        "name": "请先输入标签名称，再搜索旧稿挂接。",
        "none": "没有匹配的稿件。",
        "kind": "同名标签已存在且不是专栏标签，请更换名称。",
        "fail": "标签创建失败，请重试。",
    }
    context["msg"] = error_messages.get((request.GET.get("err") or "").strip(), "")

    applied = (request.GET.get("applied") or "") == "1"
    if applied:
        context["ok_msg"] = (
            f"已挂接 {_to_int(request.GET.get('attached'), 0)} 篇"
            f"（此前已挂接 {_to_int(request.GET.get('already'), 0)} 篇保持不变）。"
        )

    if not name:
        return render(request, "tags/attach.html", context)

    queryset, pattern = _attach_queryset(name, mode)
    existing = Tag.objects.filter(name=name).first()
    context["existing"] = existing
    if existing is not None and _to_int(existing.kind, 3) != 3:
        context["conflict"] = "同名标签已存在且不是专栏标签，请更换名称后再挂接。"
        return render(request, "tags/attach.html", context)

    total = queryset.count()
    samples = list(
        queryset.order_by("-id").values("id", "DocTitle", "DocTitlePlain")[:30]
    )
    context["matched_total"] = total
    context["samples"] = [
        {
            "id": row["id"],
            "title": row["DocTitle"] or "",
            "hit": "标题" if pattern in (row["DocTitlePlain"] or "") else "正文",
        }
        for row in samples
    ]
    return render(request, "tags/attach.html", context)


@role_required()
def tag_attach_apply(request):
    """确认挂接：创建或复用同名专栏标签，按匹配结果幂等批量挂接。"""
    if request.method != "POST":
        return HttpResponseBadRequest("仅支持 POST")
    if not _is_editor(request.user):
        return redirect("/docs/?denied=area")

    name = _normalize_col(request.POST.get("name"))
    mode = "any" if (request.POST.get("mode") or "") == "any" else "marker"
    color = tag_color(request.POST.get("color"))
    if not name:
        return _redirect("/tags/attach/", err="name")

    queryset, _pattern = _attach_queryset(name, mode)
    doc_ids = list(queryset.values_list("id", flat=True))
    if not doc_ids:
        return _redirect("/tags/attach/", name=name, mode=mode, err="none")

    tag = Tag.objects.filter(name=name).first()
    if tag is not None and _to_int(tag.kind, 3) != 3:
        return _redirect("/tags/attach/", name=name, mode=mode, err="kind")

    created = False
    if tag is None:
        try:
            tag = Tag.objects.create(name=name, color=color, kind=3)
            created = True
        except IntegrityError:
            tag = Tag.objects.filter(name=name).first()
    if tag is None:
        return _redirect("/tags/attach/", name=name, mode=mode, err="fail")

    already = set(
        DocTag.objects.filter(tags_id=tag.id, doc_id__in=doc_ids).values_list(
            "doc_id", flat=True
        )
    )
    new_ids = [doc_id for doc_id in doc_ids if doc_id not in already]
    if new_ids:
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.executemany(
                    "INSERT INTO doc_tags (doc_id,tags_id) VALUES (%s,%s) "
                    "ON DUPLICATE KEY UPDATE tags_id=tags_id",
                    [(doc_id, tag.id) for doc_id in new_ids],
                )
    return _redirect(
        "/tags/attach/",
        name=name,
        mode=mode,
        applied=1,
        attached=len(new_ids),
        already=len(already),
        tag=tag.id,
        created=1 if created else 0,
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
    return _redirect("/tags/maint/", fixed="kind")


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
    return _redirect("/tags/maint/", fixed="type")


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
    return _redirect("/tags/maint/", fixed="plat")
