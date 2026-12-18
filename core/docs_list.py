"""稿件列表与批量操作：列表筛选、审稿、删除、批量挂接标签。

由原 docs_views.py 按功能拆出（P2 结构整理），行为未改。
"""

from __future__ import annotations

import re

from datetime import datetime, timedelta
from urllib.parse import quote

from django.db import transaction
from django.db.models import Count, F, Max, OuterRef, Q, Subquery
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.urls import reverse
from django.shortcuts import redirect, render

from django.views.decorators.http import require_GET, require_POST

from core.decorators import require_perm, role_required
from core.doclist import collaborator_map as _collaborator_map
from core.doclist import doc_type_of as _doc_type
from core.doclist import fmt_datetime as _fmt_datetime
from core.doclist import short_datetime as _short_datetime
from core.doclist import fmt_play_date as _fmt_play_date
from core import doc_classify, doclist, office_pdf, platforms as platform_service, rbac
from core.doclist import recycle_purge_expired, restore as _restore, status_of as _status, hard_delete as _hard_delete, soft_delete as _soft_delete
from core.doclist import tag_map as _tag_map

from core.models import Doc, DocTag, OAUser, SiteSetting, Tag

from core import scope as doc_scope
from core.common import is_editor, paginate, parse_date, parse_ids, to_int

ROWS_PER_PAGE = 30  # 稿件表行高更矮，每页比 PAGE_SIZE(20) 多放一些
SORT_KEYS = {"id", "play", "submit", "reporter"}
_REVDIFF_CLEAN = re.compile(r"[^\t\x1e\x1f\x20-\uffff]")
_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")

@role_required()
def doc_list(request):
    denied = require_perm(request, "docs.view", raise_exception=True)
    if denied:
        return denied
    user = request.user
    sort_key = (request.GET.get("sort") or "").strip()
    sort_dir = (request.GET.get("dir") or "").strip()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"
    if sort_key not in SORT_KEYS:
        sort_key = ""

    # 可见范围统一由身份组权限决定（own/group/all）；原先按旧角色字段
    # `user.role == "jz"` 过滤，但该字段在权限重构后已无人赋值（恒为 guest），
    # 等于所有人都能看到全部稿件。
    # 列表只取展示列：DocContent/DocPlain 是长文本，深分页（大 OFFSET）时
    # 每个被跳过的行都会被读取，携带大字段会把扫描成本放大几个数量级
    # （v1/gjgl.asp 当年同样因此把 SELECT d.* 改成了只取展示列）。
    # 存储池：默认只查热区（pool=0）；管理员可在站点设置开「包含冷备」
    include_archived = doclist.archive_include_enabled()
    # 存储池筛选：存储池页的「仅看此人冷备」等入口用 `?pool=1&reporter=N` 直达。
    # 不传时按站点开关（默认只看热区）；pool=all 表示热区与冷备都看。
    pool_filter = (request.GET.get("pool") or "").strip()
    reporter_filter = to_int(request.GET.get("reporter"), 0)
    # 平台筛选：优先平台编码，兼容旧参数 type/docType（含历史整数 0/1）
    platform_raw = (
        request.GET.get("platform")
        or request.GET.get("type")
        or request.GET.get("docType")
        or ""
    ).strip()
    selected_platform = (
        platform_service.resolve_platform(platform_raw) if platform_raw else None
    )
    type_filter = selected_platform["code"] if selected_platform else ""
    queryset = (Doc.objects.all()
                .filter(doc_scope.filter_q(user))
                .defer("DocContent", "DocPlain"))
    if pool_filter in ("0", "1", "all"):
        queryset = queryset.filter(deleted_at__isnull=True)
        if pool_filter == "1":
            queryset = queryset.filter(pool=1)
        elif pool_filter == "0":
            queryset = queryset.filter(pool=0)
    else:
        queryset = queryset.filter(doclist.pool_q(include_archived))
    if reporter_filter:
        queryset = queryset.filter(Reporter=reporter_filter)
    if selected_platform:
        # type 是历史可空字段，NULL 在列表里按 legacy_type=0 的平台展示
        queryset = queryset.filter(platform_service.doc_filter(selected_platform))

    reporter_name = Subquery(
        OAUser.objects.filter(pk=OuterRef("Reporter")).values("username")[:1]
    )
    queryset = queryset.annotate(reporter_name=reporter_name)
    if sort_key == "play":
        order = F("gjdata").asc(nulls_last=True) if sort_dir == "asc" else F("gjdata").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "submit":
        order = F("DocData").asc(nulls_last=True) if sort_dir == "asc" else F("DocData").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "reporter":
        order = F("reporter_name").asc(nulls_last=True) if sort_dir == "asc" else F("reporter_name").desc(nulls_last=True)
        queryset = queryset.order_by(order, "-id")
    elif sort_key == "id":
        queryset = queryset.order_by("id" if sort_dir == "asc" else "-id")
    else:
        queryset = queryset.order_by("-id")

    # 页码：新名 page 优先，旧名 iPageNum 兼容（老书签/外链不失效）
    page_raw = request.GET.get("page") or request.GET.get("iPageNum")
    docs, page, total_pages, total = paginate(queryset, page_raw, ROWS_PER_PAGE)
    doc_ids = [d.id for d in docs]
    tags = _tag_map(doc_ids)
    collaborators = _collaborator_map(doc_ids, {d.id: d.Reporter for d in docs})

    rows = []
    for doc in docs:
        status = _status(doc.status)
        dtype = _doc_type(doc.type)
        platform = platform_service.platform_for_doc(dtype)
        rows.append(
            {
                "id": doc.id,
                "title": doc.DocTitle or "",
                "submit": _fmt_datetime(doc.DocData),
                "play": _fmt_play_date(doc.gjdata),
                "submit_short": _short_datetime(_fmt_datetime(doc.DocData)),
                "play_short": _short_datetime(_fmt_play_date(doc.gjdata)),
                "reporter": doc.reporter_name or "未知记者",
                "status": status,
                "type": dtype,
                "platform_code": platform["code"],
                "platform_name": platform["name"],
                "platform_color": platform["color"],
                "platform_icon": platform["icon"],
                "tags": tags.get(doc.id, []),
                "extra_count": collaborators.get(doc.id, {}).get("count", 0),
                "extra_names": "、".join(collaborators.get(doc.id, {}).get("names", [])),
                # 无编辑权时列表显示「阅读」而非「编辑」（避免点进去才被拒）
                "can_edit": doc_scope.can_edit(user, doc),
                # 冷备标记：仅在「纳入查询」或显式 pool 筛选时可能出现，给行加标识
                "cold": int(doc.pool or 0) == 1,
            }
        )

    current_sort = sort_key or "id"
    next_dir = "asc" if sort_dir == "desc" else "desc"

    # 筛选条件要带进排序链接与分页链接，否则翻页/换序会把筛选丢掉
    base_params = []
    if pool_filter:
        base_params.append("pool=%s" % pool_filter)
    if reporter_filter:
        base_params.append("reporter=%d" % reporter_filter)
    if type_filter:
        base_params.append("platform=%s" % type_filter)
    filter_qs = ("&".join(base_params) + "&") if base_params else ""
    sort_params = list(base_params)
    if sort_key:
        sort_params += ["sort=%s" % sort_key, "dir=%s" % sort_dir]
    page_base = ("?" + "&".join(sort_params) + "&page=") if sort_params else "?page="

    filter_note = ""
    if reporter_filter or pool_filter or type_filter:
        bits = []
        if reporter_filter:
            name = (
                OAUser.objects.filter(pk=reporter_filter)
                .values_list("username", flat=True).first() or ("#%d" % reporter_filter)
            )
            bits.append("记者：%s" % name)
        if selected_platform:
            bits.append("平台：%s" % selected_platform["name"])
        if reporter_filter or pool_filter:
            bits.append({"1": "范围：冷备池", "0": "范围：热区",
                         "all": "范围：热区 + 冷备"}.get(pool_filter, "范围：按站点开关"))
        filter_note = " / ".join(bits)

    denied_messages = {
        "edit": "无稿件编辑权限：记者仅可编辑本人采写或参与合作的稿件",
        "review": "无审稿权限：仅编辑与管理员可执行审稿",
        "del": "无删除权限：仅编辑与管理员可删除稿件",
        "area": "无管理区域访问权限，已返回稿件库",
    }
    denied_msg = denied_messages.get((request.GET.get("denied") or "").strip(), "")
    if is_editor(user):
        newest_doc_id = Doc.objects.order_by("-id").values_list("id", flat=True).first() or 0
    else:
        newest_doc_id = 0

    return render(
        request,
        "docs/list.html",
        {
            "rows": rows,
            "total": total,
            "page": page,
            "total_pages": total_pages,
            "is_editor": is_editor(user),
            "scope_note": doc_scope.note(user),
            "scope_label": doc_scope.short_note(user),
            "newdoc_alert": is_editor(user),
            "newest_doc_id": newest_doc_id,
            "denied_msg": denied_msg,
            "sort_key": sort_key,
            "sort_dir": sort_dir,
            "current_sort": current_sort,
            "next_dir": next_dir,
            "page_base": page_base,
            "filter_qs": filter_qs,
            "filter_note": filter_note,
            "pool_filter": pool_filter,
            "reporter_filter": reporter_filter,
            "type_filter": type_filter,
            "next_url": request.get_full_path(),
            "odf_available": office_pdf.available(),
            "tag_options": list(Tag.objects.exclude(kind=1).order_by("kind", "id")),
            "platform_options": platform_service.choices(),
            "platform_filter_options": platform_service.choices(
                current_code=type_filter
            ),
            "batch_msg": _classify_msg(request),
        },
    )

@require_POST
@role_required()
def doc_batch_tag(request):
    """批量挂接标签；可同时指定平台。平台与标签共用「批量归类」权限。"""
    denied = require_perm(request, "docs.tag")
    if denied:
        return denied
    ids = parse_ids(request.POST)
    tag_id = to_int(request.POST.get("tagid"), 0)
    platform_raw = (request.POST.get("platform") or "").strip()
    chosen_platform = (
        platform_service.resolve_platform(platform_raw) if platform_raw else None
    )
    apply_platform = chosen_platform is not None
    next_url = request.POST.get("next") or "/docs/"
    if not (next_url.startswith("/docs/") or next_url.startswith("/search/")):
        next_url = "/docs/"
    tag = Tag.objects.filter(pk=tag_id).first() if tag_id else None
    tag_valid = tag is not None and to_int(tag.kind, 3) in (2, 3)
    if not ids or (not tag_valid and not apply_platform) or (tag is not None and not tag_valid):
        separator = "&" if "?" in next_url else "?"
        return redirect(f"{next_url}{separator}tagged=bad")
    existing = set(Doc.objects.filter(id__in=ids).values_list("id", flat=True))
    targets = [doc_id for doc_id in ids if doc_id in existing]
    with transaction.atomic():
        if apply_platform:
            Doc.objects.filter(id__in=targets).update(
                type=int(chosen_platform["legacy_type"])
            )
        if tag_valid:
            kind = to_int(tag.kind, 3)
            if kind == 2:
                # 同类别标签互斥：按 doc_id 集合一次删除，而不是逐篇 DELETE
                DocTag.objects.filter(
                    doc_id__in=targets,
                    tag_id__in=Tag.objects.filter(kind=2).values("id"),
                ).delete()
            # 批量挂接：N 篇一次往返（原实现逐篇 INSERT），ignore_conflicts 等价于
            # 原来的 ON DUPLICATE KEY UPDATE（已存在的关联直接跳过）
            DocTag.objects.bulk_create(
                [DocTag(doc_id=doc_id, tag_id=tag_id) for doc_id in targets],
                ignore_conflicts=True,
            )
    separator = "&" if "?" in next_url else "?"
    extra = "&platform_changed=1" if apply_platform else ""
    return redirect(f"{next_url}{separator}tagged={len(existing)}{extra}")


def _classify_msg(request) -> str:
    """批量归类/挂接后的统一提示。"""
    if (request.GET.get("classified") or "") == "1":
        return (
            "已按规则处理 %s 篇：更新平台 %s 篇、类型标签 %s 篇、追加专栏 %s 条。"
            % (
                to_int(request.GET.get("scanned"), 0),
                to_int(request.GET.get("platform"), 0),
                to_int(request.GET.get("type"), 0),
                to_int(request.GET.get("columns"), 0),
            )
        )
    tagged = request.GET.get("tagged") or ""
    if tagged.isdigit():
        if request.GET.get("platform_changed") == "1":
            return f"已为 {tagged} 篇稿件更新平台并处理标签。"
        return f"已为 {tagged} 篇稿件挂接标签。"
    if tagged == "bad":
        return "标签无效，未执行挂接。"
    return ""


@require_GET
@role_required()
def docs_batch_classify_preview(request):
    """批量归类预览：按规则计算选中稿件的建议，不写库。"""
    user = request.user
    if not rbac.has_perm(user, "docs.tag"):
        return JsonResponse(
            {"ok": False, "msg": "无批量归类权限"},
            status=403,
            json_dumps_params={"ensure_ascii": False},
        )
    ids = parse_ids(request.GET.getlist("ids") or [request.GET.get("ids", "")])
    if not ids:
        return JsonResponse(
            {"ok": False, "msg": "请先勾选稿件"},
            status=400,
            json_dumps_params={"ensure_ascii": False},
        )
    if len(ids) > 100:
        return JsonResponse(
            {"ok": False, "msg": "一次最多处理 100 篇，请缩小选择范围"},
            status=400,
            json_dumps_params={"ensure_ascii": False},
        )
    rules = doc_classify.load_rules()
    need_signals = doc_classify.rules_need_signals(rules)
    fields = ["id", "DocTitle", "DocTitlePlain", "DocPlain", "type"]
    if need_signals:
        fields.append("DocContent")
    found = {
        int(doc["id"]): doc
        for doc in Doc.objects.filter(id__in=ids).values(*fields)
    }
    docs = [found[doc_id] for doc_id in ids if doc_id in found]
    rows = doc_classify.preview_docs(docs, rules)
    response = JsonResponse(
        {"ok": True, "rows": rows, "max": 100},
        json_dumps_params={"ensure_ascii": False},
    )
    response["Cache-Control"] = "no-store"
    return response


@require_POST
@role_required()
def docs_batch_classify_apply(request):
    """批量归类应用：按规则或手工选项写回平台与标签。"""
    denied = require_perm(request, "docs.tag")
    if denied:
        return denied
    ids = parse_ids(request.POST)
    next_url = request.POST.get("next") or "/docs/"
    if not (next_url.startswith("/docs/") or next_url.startswith("/search/")):
        next_url = "/docs/"
    if not ids:
        separator = "&" if "?" in next_url else "?"
        return redirect(f"{next_url}{separator}classified=1&scanned=0&platform=0&type=0&columns=0")
    rules = doc_classify.load_rules()
    summary = doc_classify.apply_classification(
        ids,
        rules,
        apply_platform=request.POST.get("apply_platform") in ("1", "on"),
        apply_type=request.POST.get("apply_type") in ("1", "on"),
        apply_columns=request.POST.get("apply_columns") in ("1", "on"),
        fill_type_only=request.POST.get("fill_type_only") in ("1", "on"),
    )
    separator = "&" if "?" in next_url else "?"
    return redirect(
        f"{next_url}{separator}classified=1&scanned={summary['scanned']}"
        f"&platform={summary['platform_changed']}&type={summary['type_changed']}"
        f"&columns={summary['columns_added']}"
    )

@require_POST
@role_required()
def doc_review(request, doc_id: int, st: int):
    denied = require_perm(request, "docs.review", denied_url="/docs/?denied=review")
    if denied:
        return denied
    if st not in (1, 2):
        return HttpResponseBadRequest("审稿状态不合法")
    doc = Doc.objects.filter(pk=doc_id).first()
    if doc is None:
        raise Http404
    Doc.objects.filter(pk=doc_id).update(
        status=st, modder=request.user.id, modtime=datetime.now()
    )
    return redirect("docs_list")

@require_POST
@role_required()
def doc_delete(request, doc_id: int):
    denied = require_perm(request, "docs.delete", denied_url="/docs/?denied=del")
    if denied:
        return denied
    if not Doc.objects.filter(pk=doc_id).exists():
        raise Http404
    # 软删除：进回收站（30 天惰性彻底删除）；彻底删除在回收站页由管理员执行
    _soft_delete(doc_id, request.user.id)
    return redirect("docs_list")


@role_required()
def recycle_view(request):
    denied = require_perm(request, "docs.recycle.view")
    if denied:
        return denied
    """回收站：软删稿列表（只读），可恢复/彻底删除（需 docs.recycle.restore）。"""
    expired = recycle_purge_expired(days=30)
    qs = Doc.objects.filter(deleted_at__isnull=False)
    total = qs.count()
    rows = list(qs.order_by("-deleted_at").values("id", "DocTitle", "deleted_at", "deleted_by")[:200])
    deleted_by = {
        u.id: u.username
        for u in OAUser.objects.filter(id__in=[r["deleted_by"] for r in rows if r["deleted_by"]])
    }
    for r in rows:
        r["deleted_by_name"] = deleted_by.get(r["deleted_by"], "—")
    return render(
        request,
        "docs/recycle.html",
        {"rows": rows, "total": total, "expired": expired,
         "can_restore": rbac.has_perm(request.user, "docs.recycle.restore")},
    )


@role_required()
@require_POST
def recycle_restore(request, doc_id: int):
    denied = require_perm(request, "docs.recycle.restore")
    if denied:
        return denied
    _restore(doc_id)
    return redirect("recycle_view")


@role_required()
@require_POST
def recycle_purge(request, doc_id: int):
    denied = require_perm(request, "docs.recycle.restore")
    if denied:
        return denied
    _hard_delete(doc_id)
    return redirect("recycle_view")


def _archive_filters(data) -> tuple:
    """解析归档条件（GET 预览与 POST 执行共用同一解析）。

    两种口径**互斥**（分段切换，不组合）——语义清晰优先，用户不必猜
    「记者和日期是同时选还是只能选一种」：
    - reporter：勾选的记者（可多选）；
    - date：播出日期起止范围。
    返回 (mode, Q 或 None, 描述文案)；条件为空时 Q 为 None。
    """
    mode = data.get("mode") if data.get("mode") in ("reporter", "date") else "reporter"
    if mode == "reporter":
        ids = [to_int(v, 0) for v in data.getlist("reporters") if to_int(v, 0)]
        if not ids:
            return mode, None, "未选择记者"
        names = list(
            OAUser.objects.filter(id__in=ids).values_list("username", flat=True)
        )
        desc = "记者：%s" % ("、".join(n or "#%d" % i for n, i in zip(names, ids)) or str(ids))
        return mode, Q(Reporter__in=ids), desc
    f, t = (data.get("from") or "").strip(), (data.get("to") or "").strip()
    if not f and not t:
        return mode, None, "未填写日期范围"
    q = Q()
    desc = "播出日期："
    if f:
        start = parse_date(f)
        if start is None:
            return mode, None, "起始日期格式不正确（应 YYYY-MM-DD）"
        q &= Q(gjdata__gte=start)
        desc += f + " 起"
    if t:
        end = parse_date(t)
        if end is None:
            return mode, None, "结束日期格式不正确（应 YYYY-MM-DD）"
        # 结束日含当天：用「小于次日 0 点」而非「<= 当天」，且能继续走 gjdata 索引
        q &= Q(gjdata__lt=end + timedelta(days=1))
        desc += (" ~ " if f else "") + t + " 止"
    return mode, q, desc


@role_required()
def archive_view(request):
    """存储池管理：一个选择面 + 一份台账。

    页面只留两段：① 归档范围（记者总览表即多选名单；同一区块可切到按播出日期）；
    ② 操作台账。合并的理由：总览与多选名单本来就是同一批记者，分开等于把名单
    列两遍，人越多越难对照；勾选列也正好承接原来逐行的「归档 / 还原」动作。

    记者口径不再单独做「命中预览」——表格里已给出每人的热区/冷备篇数，勾选条
    实时汇总，直接提交即可；日期口径才需要一次「查询命中」再执行。
    """
    denied = require_perm(request, "docs.archive.manage")
    if denied:
        return denied
    include_archived = doclist.archive_include_enabled()
    result = request.GET.get("result", "")
    scope_mode = "date" if (request.GET.get("mode") or "") == "date" else "reporter"
    kw = (request.GET.get("kw") or "").strip()
    date_from = (request.GET.get("from") or "").strip()
    date_to = (request.GET.get("to") or "").strip()
    # 台账「复用条件」会带回 ?reporters=1,2：复原勾选，而不是再给一份重复的预览
    selected_ids = [to_int(v, 0) for v in request.GET.getlist("reporters") if to_int(v, 0)]

    pool_stats = doclist.pool_stats_by_reporter()
    latest_submit = {
        row["Reporter"]: row["last"]
        for row in Doc.objects.values("Reporter").annotate(last=Max("DocData"))
    }
    reporters = []
    for person in OAUser.objects.order_by("id"):
        stat = pool_stats.get(person.id, {})
        hot, cold = int(stat.get("hot", 0)), int(stat.get("cold", 0))
        reporters.append({
            "id": person.id,
            "name": person.username or ("#%d" % person.id),
            "hot": hot,
            "cold": cold,
            "total": hot + cold,
            "last_submit": (str(latest_submit.get(person.id) or ""))[:10] or "—",
            # 入库时间来自稿件本身（两种归档口径都成立）
            "pool_at": stat.get("last_at"),
        })
    totals = {
        "hot": sum(r["hot"] for r in reporters),
        "cold": sum(r["cold"] for r in reporters),
    }
    totals["total"] = totals["hot"] + totals["cold"]

    # 只列有稿件的账号：没有稿件的账号归档/还原都无意义，只会把名单拉长
    rows = [r for r in reporters if r["total"]]
    if kw:
        needle = kw.lower()
        rows = [r for r in rows if needle in r["name"].lower()]
    # 冷备多的排前面：管理员最想先看到谁已经在里面
    rows.sort(key=lambda r: (-r["cold"], r["id"]))

    selected = set(selected_ids)
    selected_rows = [r for r in rows if r["id"] in selected]
    selected_hot = sum(r["hot"] for r in selected_rows)
    selected_cold = sum(r["cold"] for r in selected_rows)

    preview = None
    date_error = ""
    if scope_mode == "date" and (date_from or date_to):
        _, q, desc = _archive_filters(request.GET)
        if q is None:
            date_error = desc
        else:
            base = Doc.objects.filter(q).exclude(deleted_at__isnull=False)
            # 同时给出热区/冷备拆分：全是冷备时「移入」没有意义，全在热区时「移回」也没有
            agg = base.aggregate(total=Count("id"), cold=Count("id", filter=Q(pool=1)))
            count, cold = int(agg["total"] or 0), int(agg["cold"] or 0)
            preview = {"count": count, "cold": cold, "hot": count - cold, "desc": desc}

    return render(
        request,
        "docs/archive.html",
        {"rows": rows, "totals": totals, "scope_mode": scope_mode, "kw": kw,
         "selected_ids": selected_ids, "selected_count": len(selected_rows),
         "selected_hot": selected_hot, "selected_cold": selected_cold,
         "date_from": date_from, "date_to": date_to, "date_error": date_error,
         "logs": doclist.recent_pool_logs(20),
         "include_archived": include_archived,
         "result_level": request.GET.get("level", ""),
         "preview": preview, "result": result},
    )


@role_required()
@require_POST
def archive_apply(request):
    """存储池动作：archive/restore 批量改 pool；set_include 存全站开关。

    批量改动与台账写入放在**同一事务**：要么都生效，要么都不生效。否则会出现
    「稿件进了冷备池、台账却没记」这种事后无法追溯的状态。
    """
    denied = require_perm(request, "docs.archive.manage")
    if denied:
        return denied
    action = request.POST.get("action")

    if action == "set_include":
        # 「把冷备池纳入查询」是站点级开关（site_settings.archive_include）
        on = "1" if (request.POST.get("on") or "") == "1" else ""
        with transaction.atomic():
            SiteSetting.objects.update_or_create(
                setting_key="archive_include", defaults={"setting_value": on}
            )
            doclist.log_pool_op(
                request.user, "include", mode="site",
                cond_text="纳入查询：%s" % ("开" if on else "关"),
            )
        result = "已%s把冷备池纳入查询。" % ("" if on else "取消")
        return redirect(reverse("archive_view") + "?result=" + quote(result))

    if action not in ("archive", "restore"):
        return redirect(reverse("archive_view"))
    mode, q, desc = _archive_filters(request.POST)
    if q is None:
        # 空选择/非法日期不能静默跳回（用户会以为点了没反应）：把原因带回页面
        return redirect(reverse("archive_view") + "?result=" + quote(desc) + "&level=warn")

    reporter_ids = (
        [to_int(v, 0) for v in request.POST.getlist("reporters") if to_int(v, 0)]
        if mode == "reporter" else []
    )
    date_from = date_to = None
    if mode == "date":
        date_from = parse_date(request.POST.get("from"))
        date_to = parse_date(request.POST.get("to"))

    into_pool = 1 if action == "archive" else 0
    with transaction.atomic():
        n = (Doc.objects.filter(q).exclude(deleted_at__isnull=False)
             .update(pool=into_pool, pool_at=(datetime.now() if into_pool else None)))
        doclist.log_pool_op(
            request.user, action, mode=mode, cond_text=desc, doc_count=n,
            reporter_ids=reporter_ids, date_from=date_from, date_to=date_to,
        )
    result = "%s：%d 篇已%s冷备池。" % (
        desc, n, "移入" if action == "archive" else "移出")
    return redirect(reverse("archive_view") + "?result=" + quote(result))