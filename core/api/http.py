"""API 统一响应信封与请求参数解析。

契约要求所有响应形如 `{ok, data, meta}` / `{ok, error:{code, message}}`，
且时间统一按 `Asia/Shanghai` 墙上时间输出（`USE_TZ=False`，不涉及时区换算）。
参数错误统一抛 `ApiParamError`，由 `core.api.auth.api_endpoint` 转成 400。
"""

from __future__ import annotations

from datetime import datetime

from django.http import JsonResponse


class ApiParamError(ValueError):
    """请求参数不合法（对应 HTTP 400 / code=invalid_param）。"""


class ApiForbidden(Exception):
    """token 有能力但当前请求被策略拒绝（对应 HTTP 403 / code=forbidden）。"""


def envelope(data=None, *, meta: dict | None = None, status: int = 200) -> JsonResponse:
    body = {"ok": True, "data": data}
    if meta:
        body["meta"] = meta
    return JsonResponse(
        body, status=status, json_dumps_params={"ensure_ascii": False}
    )


def fail(code: str, message: str, status: int) -> JsonResponse:
    return JsonResponse(
        {"ok": False, "error": {"code": code, "message": message}},
        status=status,
        json_dumps_params={"ensure_ascii": False},
    )


def fmt_datetime(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""


def fmt_date(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d") if value else ""


def int_param(request, name: str, default: int, *,
              minimum: int | None = None, maximum: int | None = None) -> int:
    raw = request.GET.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ApiParamError("%s 必须是整数" % name) from exc
    if minimum is not None and value < minimum:
        raise ApiParamError("%s 不能小于 %d" % (name, minimum))
    if maximum is not None and value > maximum:
        raise ApiParamError("%s 不能大于 %d" % (name, maximum))
    return value


def opt_int_param(request, name: str) -> int | None:
    raw = request.GET.get(name)
    if raw is None or raw.strip() == "":
        return None
    return int_param(request, name, 0)


def date_param(request, name: str, *, required: bool = False):
    """解析 `YYYY-MM-DD`；空值按 required 决定返回 None 或报错。"""
    raw = (request.GET.get(name) or "").strip()
    if not raw:
        if required:
            raise ApiParamError("%s 不能为空" % name)
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ApiParamError("%s 应为 YYYY-MM-DD" % name) from exc


def datetime_param(request, name: str, *, required: bool = False):
    """解析 `YYYY-MM-DD HH:MM:SS`（也接受纯日期，按当天 00:00:00 处理）。"""
    raw = (request.GET.get(name) or "").strip()
    if not raw:
        if required:
            raise ApiParamError("%s 不能为空" % name)
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    raise ApiParamError("%s 应为 YYYY-MM-DD HH:MM:SS 或 YYYY-MM-DD" % name)
