"""界面配色主题：用 BS6 的主题令牌（`--bs-primary-*` + 导航渐变）实现换肤。

设计原则（BS6 标准用法）：
- **所见即所得**：导航渐变 = 预览色卡 = 登录背景（同名主题），不再另造深色变体；
- 实心按钮/徽标走 `--bs-primary-bg`，其上的文字用 `--bs-primary-contrast`
  （浅色主色配深字、深色主色配白字，按对比度选择，这是 BS6 的 `--bs-theme-contrast` 机制）；
- 主栏文字颜色 `--app-nav-fg` 跟随背景明暗：天蓝/墨色用白字，晨雾蓝/暖阳/新闻纸用深字；
- 每个账号可在「我的资料」里覆盖配色（存 `site_settings.theme_user_<uid>`），
  全站默认由站点设置指定（`site.theme`），普通账号只能选预设。
"""

from __future__ import annotations

from core.models import SiteSetting

USER_PREFIX = "theme_user_"

# 每套主题：
#   gradient  导航渐变（= 预览色卡 = 同名登录背景）
#   nav_*     主栏上的文字/悬停/激活/徽标（浅色渐变配深字，深色渐变配白字）
#   primary   实心按钮/徽标的底色；contrast 是它上面的文字色
#   fg/emphasis/subtle/muted/border/ring  链接、浅底徽标、焦点环等派生量
THEMES: dict[str, dict] = {
    "blue": {
        "label": "天蓝（默认）",
        "gradient": "linear-gradient(135deg, #1a5fb4 0%, #3584e4 60%, #62a0ea 100%)",
        "swatch": "linear-gradient(135deg, #1a5fb4, #62a0ea)",
        "nav_fg": "#fff",
        "nav_hover": "rgba(0, 0, 0, .22)",
        "nav_active": "rgba(0, 0, 0, .24)",
        "nav_badge": "rgba(0, 0, 0, .28)",
        "nav_badge_border": "rgba(255, 255, 255, .55)",
        "nav_outline_border": "rgba(255, 255, 255, .6)",
        "nav_outline_border_hover": "rgba(255, 255, 255, .95)",
        "nav_outline_hover": "rgba(255, 255, 255, .16)",
        "nav_border": "rgba(255, 255, 255, .18)",
        "primary": "#1d5caf",
        "fg": "#1d5caf",
        "emphasis": "#164a8c",
        "subtle": "#e8eff9",
        "muted": "#d5e2f5",
        "border": "#b9cfe9",
        "ring": "rgba(29, 92, 175, .35)",
        "contrast": "#fff",
    },
    "sky": {
        "label": "晨雾蓝",
        "gradient": "linear-gradient(155deg, #eef6ff 0%, #d7e9ff 48%, #bcd8f7 100%)",
        "swatch": "linear-gradient(155deg, #eef6ff, #bcd8f7)",
        "nav_fg": "#1f4e79",
        "nav_hover": "rgba(31, 78, 121, .10)",
        "nav_active": "rgba(31, 78, 121, .16)",
        "nav_badge": "rgba(31, 78, 121, .10)",
        "nav_badge_border": "rgba(31, 78, 121, .30)",
        "nav_outline_border": "rgba(31, 78, 121, .35)",
        "nav_outline_border_hover": "rgba(31, 78, 121, .55)",
        "nav_outline_hover": "rgba(31, 78, 121, .12)",
        "nav_border": "rgba(31, 78, 121, .18)",
        "primary": "#1f5f93",
        "fg": "#1f5f93",
        "emphasis": "#17496f",
        "subtle": "#e9f2fa",
        "muted": "#d6e7f6",
        "border": "#b7d2ea",
        "ring": "rgba(31, 95, 147, .35)",
        "contrast": "#fff",
    },
    "ink": {
        "label": "墨色",
        "gradient": "linear-gradient(135deg, #243449 0%, #141c2b 60%, #0b1020 100%)",
        "swatch": "linear-gradient(135deg, #243449, #0b1020)",
        "nav_fg": "#fff",
        "nav_hover": "rgba(255, 255, 255, .12)",
        "nav_active": "rgba(255, 255, 255, .18)",
        "nav_badge": "rgba(255, 255, 255, .16)",
        "nav_badge_border": "rgba(255, 255, 255, .40)",
        "nav_outline_border": "rgba(255, 255, 255, .45)",
        "nav_outline_border_hover": "rgba(255, 255, 255, .8)",
        "nav_outline_hover": "rgba(255, 255, 255, .12)",
        "nav_border": "rgba(255, 255, 255, .18)",
        "primary": "#334155",
        "fg": "#334155",
        "emphasis": "#1f2a3a",
        "subtle": "#eef1f5",
        "muted": "#e0e5ec",
        "border": "#c3cbd6",
        "ring": "rgba(51, 65, 85, .35)",
        "contrast": "#fff",
    },
    "warm": {
        "label": "暖阳",
        "gradient": "linear-gradient(155deg, #fff8ef 0%, #ffe9cf 55%, #ffd9ae 100%)",
        "swatch": "linear-gradient(155deg, #fff8ef, #ffd9ae)",
        "nav_fg": "#7c3f0a",
        "nav_hover": "rgba(124, 63, 10, .10)",
        "nav_active": "rgba(124, 63, 10, .16)",
        "nav_badge": "rgba(124, 63, 10, .10)",
        "nav_badge_border": "rgba(124, 63, 10, .30)",
        "nav_outline_border": "rgba(124, 63, 10, .35)",
        "nav_outline_border_hover": "rgba(124, 63, 10, .55)",
        "nav_outline_hover": "rgba(124, 63, 10, .12)",
        "nav_border": "rgba(124, 63, 10, .18)",
        "primary": "#b45309",
        "fg": "#92400e",
        "emphasis": "#7a3d08",
        "subtle": "#fdf1e3",
        "muted": "#f9e2c6",
        "border": "#ecc79b",
        "ring": "rgba(180, 83, 9, .35)",
        "contrast": "#fff",
    },
    "paper": {
        "label": "新闻纸",
        "gradient": "linear-gradient(155deg, #f8f8f6 0%, #ecebe5 100%)",
        "swatch": "linear-gradient(155deg, #f8f8f6, #ecebe5)",
        "nav_fg": "#44403c",
        "nav_hover": "rgba(68, 64, 60, .10)",
        "nav_active": "rgba(68, 64, 60, .16)",
        "nav_badge": "rgba(68, 64, 60, .10)",
        "nav_badge_border": "rgba(68, 64, 60, .30)",
        "nav_outline_border": "rgba(68, 64, 60, .35)",
        "nav_outline_border_hover": "rgba(68, 64, 60, .55)",
        "nav_outline_hover": "rgba(68, 64, 60, .12)",
        "nav_border": "rgba(68, 64, 60, .18)",
        "primary": "#57534e",
        "fg": "#57534e",
        "emphasis": "#3f3b37",
        "subtle": "#f4f3f0",
        "muted": "#eae8e3",
        "border": "#d6d3cd",
        "ring": "rgba(87, 83, 78, .35)",
        "contrast": "#fff",
    },
}

DEFAULT = "blue"
KEYS: tuple[str, ...] = tuple(THEMES)

# 导航为深色渐变（主栏白字）的主题；登录背景同样偏深，品牌文字需要反白
DARK_NAV = frozenset({"blue", "ink"})


def valid(key: str | None) -> bool:
    return (key or "").strip() in THEMES


def theme(key: str | None) -> dict:
    return THEMES.get((key or "").strip(), THEMES[DEFAULT])


def token_style(key: str | None) -> str:
    """拼成可直接放到 `<html style>` 的 CSS 变量串（单一数据源，不另写 CSS 块）。"""
    spec = theme(key)
    style = (
        "--bs-primary-base: %(primary)s;"
        "--bs-primary-bg: %(primary)s;"
        "--bs-primary-fg: %(fg)s;"
        "--bs-primary-fg-emphasis: %(emphasis)s;"
        "--bs-primary-bg-subtle: %(subtle)s;"
        "--bs-primary-bg-muted: %(muted)s;"
        "--bs-primary-border: %(border)s;"
        "--bs-primary-focus-ring: %(ring)s;"
        "--bs-primary-contrast: %(contrast)s;"
        "--app-navbar-gradient: %(gradient)s;"
        "--app-nav-fg: %(nav_fg)s;"
        "--app-nav-hover: %(nav_hover)s;"
        "--app-nav-active: %(nav_active)s;"
        "--app-nav-badge: %(nav_badge)s;"
        "--app-nav-badge-border: %(nav_badge_border)s;"
        "--app-nav-outline-border: %(nav_outline_border)s;"
        "--app-nav-outline-border-hover: %(nav_outline_border_hover)s;"
        "--app-nav-outline-hover: %(nav_outline_hover)s;"
        "--app-nav-border: %(nav_border)s;"
    )
    style = style % spec
    if "%(" in style:  # 自检：格式串没被替换（新令牌没写进模板串）
        raise RuntimeError("主题令牌替换失败：%s" % style[:80])
    return style


def options() -> list[dict]:
    return [
        {
            "key": key,
            "label": spec["label"],
            "swatch": spec["swatch"],
            "gradient": spec["gradient"],
            "nav_fg": spec["nav_fg"],
            "primary": spec["primary"],
            "contrast": spec["contrast"],
        }
        for key, spec in THEMES.items()
    ]


def site_default() -> str:
    from core import siteconfig

    key = (siteconfig.site_theme() or "").strip()
    return key if valid(key) else DEFAULT


def user_choice(uid: int | None) -> str:
    if not uid:
        return ""
    row = SiteSetting.objects.filter(setting_key=USER_PREFIX + str(uid)).first()
    return (row.setting_value or "").strip() if row else ""


def set_user_choice(uid: int, key: str) -> None:
    """`key` 为空表示「跟随站点」；不存非法值。"""
    setting_key = USER_PREFIX + str(uid)
    key = (key or "").strip()
    if not key:
        SiteSetting.objects.filter(setting_key=setting_key).delete()
        return
    if not valid(key):
        return
    SiteSetting.objects.update_or_create(
        setting_key=setting_key, defaults={"setting_value": key}
    )


def resolve(user, preview: str = "") -> tuple[str, bool]:
    """返回 (主题 key, 是否是用户自己选的)。

    预览参数 `preview` 只给已登录用户用（用于样式验收截图），不落库。
    """
    if valid(preview) and getattr(user, "is_authenticated", False):
        return (preview or "").strip(), False
    override = user_choice(getattr(user, "id", None))
    if valid(override):
        return override, True
    return site_default(), False
