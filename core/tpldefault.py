"""默认模板（单据打印/导出未指定模板时的回退）。

存在 `site_settings` 键值表里（`tpl_default_rundown` / `tpl_default_docform`），
**不新增表、不新增列**——旧站把「第一个模板」当默认，改动模板顺序就会悄悄改变输出，
这里改为显式指定，语义更可控。
"""

from __future__ import annotations

from core.models import SiteSetting

KEYS = {"rundown": "tpl_default_rundown", "docform": "tpl_default_docform"}


def get_default_id(kind: str) -> int:
    key = KEYS.get(kind)
    if not key:
        return 0
    try:
        value = SiteSetting.objects.filter(setting_key=key).values_list(
            "setting_value", flat=True).first()
    except Exception:  # noqa: BLE001 —— 设置表异常不应让打印失败
        return 0
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def set_default_id(kind: str, tpl_id: int) -> None:
    key = KEYS.get(kind)
    if not key or tpl_id <= 0:
        return
    SiteSetting.objects.update_or_create(
        setting_key=key, defaults={"setting_value": str(int(tpl_id))})


def clear_default(kind: str) -> None:
    key = KEYS.get(kind)
    if key:
        SiteSetting.objects.filter(setting_key=key).delete()
