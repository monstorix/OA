"""界面配色主题：用 BS6 的主题令牌（`--bs-primary-*` + 导航底色）实现换肤。

设计原则（BS6 标准用法）：
- **所见即所得**：导航底色 = 预览色卡 = 登录背景（同名主题），不再另造深色变体；
- **克制配色**：导航使用单一低饱和底色，避免高饱和三色渐变喧宾夺主；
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
#   gradient  导航底色（= 预览色卡 = 同名登录背景；字段名保留兼容，值为纯色）
#   nav_*     主栏上的文字/悬停/激活/徽标（浅色导航配深字，深色导航配白字）
#   primary   实心按钮/徽标的底色；contrast 是它上面的文字色
#   fg/emphasis/subtle/muted/border/ring  链接、浅底徽标、焦点环等派生量
THEMES: dict[str, dict] = {
    # 视觉人格：正式、克制的采编工具；导航使用单一低饱和底色，不使用高饱和三色渐变。
    # 键名（blue/sky/ink/warm/paper）与字段名 gradient 保留兼容，gradient 现为纯色值。
    "blue": {
        "label": "墨蓝（默认）",
        "gradient": "#243b53",
        "swatch": "#243b53",
        "nav_fg": "#fff",
        "nav_hover": "rgba(255, 255, 255, .10)",
        "nav_active": "rgba(255, 255, 255, .16)",
        "nav_badge": "rgba(255, 255, 255, .14)",
        "nav_badge_border": "rgba(255, 255, 255, .38)",
        "nav_outline_border": "rgba(255, 255, 255, .42)",
        "nav_outline_border_hover": "rgba(255, 255, 255, .8)",
        "nav_outline_hover": "rgba(255, 255, 255, .12)",
        "nav_border": "rgba(255, 255, 255, .14)",
        "primary": "#243b53",
        "fg": "#243b53",
        "emphasis": "#17293a",
        "subtle": "#e8edf3",
        "muted": "#d5e0ea",
        "border": "#b9c7d4",
        "ring": "rgba(36, 59, 83, .35)",
        "contrast": "#fff",
        # 暗色模式：表面由 BS6 的 light-dark() 切换；主色改用更亮、低饱和的强调色，
        # 实心按钮保留足够对比度且不与深色底融在一起。
        "dark": {
            "gradient": "#12263a",
            "nav_fg": "#fff",
            "nav_hover": "rgba(255, 255, 255, .10)",
            "nav_active": "rgba(255, 255, 255, .16)",
            "nav_badge": "rgba(255, 255, 255, .14)",
            "nav_badge_border": "rgba(255, 255, 255, .38)",
            "nav_outline_border": "rgba(255, 255, 255, .42)",
            "nav_outline_border_hover": "rgba(255, 255, 255, .8)",
            "nav_outline_hover": "rgba(255, 255, 255, .12)",
            "nav_border": "rgba(255, 255, 255, .14)",
            "primary": "#2f5f88",
            "fg": "#9cc5ec",
            "emphasis": "#c7dcf2",
            "subtle": "#1b2d3e",
            "muted": "#243a50",
            "border": "#3d5a75",
            "ring": "rgba(120, 170, 220, .45)",
            "contrast": "#fff",
        },
    },
    "sky": {
        "label": "晨雾蓝",
        "gradient": "#edf2f7",
        "swatch": "#edf2f7",
        "nav_fg": "#243b53",
        "nav_hover": "rgba(36, 59, 83, .10)",
        "nav_active": "rgba(36, 59, 83, .16)",
        "nav_badge": "rgba(36, 59, 83, .10)",
        "nav_badge_border": "rgba(36, 59, 83, .30)",
        "nav_outline_border": "rgba(36, 59, 83, .35)",
        "nav_outline_border_hover": "rgba(36, 59, 83, .55)",
        "nav_outline_hover": "rgba(36, 59, 83, .12)",
        "nav_border": "rgba(36, 59, 83, .16)",
        "primary": "#2b5f86",
        "fg": "#2b5f86",
        "emphasis": "#214a68",
        "subtle": "#e9f1f7",
        "muted": "#d8e5ef",
        "border": "#bdd0df",
        "ring": "rgba(43, 95, 134, .35)",
        "contrast": "#fff",
        "dark": {
            "gradient": "#122334",
            "nav_fg": "#fff",
            "nav_hover": "rgba(255, 255, 255, .10)",
            "nav_active": "rgba(255, 255, 255, .16)",
            "nav_badge": "rgba(255, 255, 255, .14)",
            "nav_badge_border": "rgba(255, 255, 255, .38)",
            "nav_outline_border": "rgba(255, 255, 255, .42)",
            "nav_outline_border_hover": "rgba(255, 255, 255, .8)",
            "nav_outline_hover": "rgba(255, 255, 255, .12)",
            "nav_border": "rgba(255, 255, 255, .14)",
            "primary": "#3f739b",
            "fg": "#9bc9ee",
            "emphasis": "#c4e0f7",
            "subtle": "#172b3b",
            "muted": "#20394d",
            "border": "#365872",
            "ring": "rgba(120, 170, 220, .45)",
            "contrast": "#fff",
        },
    },
    "ink": {
        "label": "墨色",
        "gradient": "#1f2937",
        "swatch": "#1f2937",
        "nav_fg": "#fff",
        "nav_hover": "rgba(255, 255, 255, .12)",
        "nav_active": "rgba(255, 255, 255, .18)",
        "nav_badge": "rgba(255, 255, 255, .16)",
        "nav_badge_border": "rgba(255, 255, 255, .40)",
        "nav_outline_border": "rgba(255, 255, 255, .45)",
        "nav_outline_border_hover": "rgba(255, 255, 255, .8)",
        "nav_outline_hover": "rgba(255, 255, 255, .12)",
        "nav_border": "rgba(255, 255, 255, .16)",
        "primary": "#1f2937",
        "fg": "#1f2937",
        "emphasis": "#111827",
        "subtle": "#eceef1",
        "muted": "#dcdfe4",
        "border": "#bfc5cd",
        "ring": "rgba(31, 41, 55, .35)",
        "contrast": "#fff",
        "dark": {
            "gradient": "#0f1115",
            "nav_fg": "#fff",
            "nav_hover": "rgba(255, 255, 255, .12)",
            "nav_active": "rgba(255, 255, 255, .18)",
            "nav_badge": "rgba(255, 255, 255, .16)",
            "nav_badge_border": "rgba(255, 255, 255, .40)",
            "nav_outline_border": "rgba(255, 255, 255, .45)",
            "nav_outline_border_hover": "rgba(255, 255, 255, .8)",
            "nav_outline_hover": "rgba(255, 255, 255, .12)",
            "nav_border": "rgba(255, 255, 255, .16)",
            "primary": "#4b5563",
            "fg": "#cbd5e1",
            "emphasis": "#e2e8f0",
            "subtle": "#1f2329",
            "muted": "#282d35",
            "border": "#434a56",
            "ring": "rgba(200, 210, 225, .35)",
            "contrast": "#fff",
        },
    },
    "warm": {
        "label": "暖阳",
        "gradient": "#f3ebe0",
        "swatch": "#f3ebe0",
        "nav_fg": "#5f4228",
        "nav_hover": "rgba(95, 66, 40, .10)",
        "nav_active": "rgba(95, 66, 40, .16)",
        "nav_badge": "rgba(95, 66, 40, .10)",
        "nav_badge_border": "rgba(95, 66, 40, .30)",
        "nav_outline_border": "rgba(95, 66, 40, .35)",
        "nav_outline_border_hover": "rgba(95, 66, 40, .55)",
        "nav_outline_hover": "rgba(95, 66, 40, .12)",
        "nav_border": "rgba(95, 66, 40, .16)",
        "primary": "#8a4f26",
        "fg": "#8a4f26",
        "emphasis": "#6f3f1e",
        "subtle": "#f6ede2",
        "muted": "#eadfd0",
        "border": "#d9c7b1",
        "ring": "rgba(138, 79, 38, .35)",
        "contrast": "#fff",
        "dark": {
            "gradient": "#2a1d12",
            "nav_fg": "#f5e9dc",
            "nav_hover": "rgba(245, 233, 220, .10)",
            "nav_active": "rgba(245, 233, 220, .16)",
            "nav_badge": "rgba(245, 233, 220, .10)",
            "nav_badge_border": "rgba(245, 233, 220, .30)",
            "nav_outline_border": "rgba(245, 233, 220, .35)",
            "nav_outline_border_hover": "rgba(245, 233, 220, .55)",
            "nav_outline_hover": "rgba(245, 233, 220, .12)",
            "nav_border": "rgba(245, 233, 220, .16)",
            "primary": "#9a5a2d",
            "fg": "#e8b98a",
            "emphasis": "#f5d4ae",
            "subtle": "#2c2017",
            "muted": "#3a2a1d",
            "border": "#5a4330",
            "ring": "rgba(230, 170, 110, .40)",
            "contrast": "#fff",
        },
    },
    "paper": {
        "label": "新闻纸",
        "gradient": "#f4f3ef",
        "swatch": "#f4f3ef",
        "nav_fg": "#44403c",
        "nav_hover": "rgba(68, 64, 60, .10)",
        "nav_active": "rgba(68, 64, 60, .16)",
        "nav_badge": "rgba(68, 64, 60, .10)",
        "nav_badge_border": "rgba(68, 64, 60, .30)",
        "nav_outline_border": "rgba(68, 64, 60, .35)",
        "nav_outline_border_hover": "rgba(68, 64, 60, .55)",
        "nav_outline_hover": "rgba(68, 64, 60, .12)",
        "nav_border": "rgba(68, 64, 60, .16)",
        "primary": "#57534e",
        "fg": "#57534e",
        "emphasis": "#3f3b37",
        "subtle": "#f4f3f0",
        "muted": "#eae8e3",
        "border": "#d6d3cd",
        "ring": "rgba(87, 83, 78, .35)",
        "contrast": "#fff",
        "dark": {
            "gradient": "#1b1a18",
            "nav_fg": "#ece8e1",
            "nav_hover": "rgba(236, 232, 225, .10)",
            "nav_active": "rgba(236, 232, 225, .16)",
            "nav_badge": "rgba(236, 232, 225, .10)",
            "nav_badge_border": "rgba(236, 232, 225, .30)",
            "nav_outline_border": "rgba(236, 232, 225, .35)",
            "nav_outline_border_hover": "rgba(236, 232, 225, .55)",
            "nav_outline_hover": "rgba(236, 232, 225, .12)",
            "nav_border": "rgba(236, 232, 225, .16)",
            "primary": "#6b655e",
            "fg": "#d6d0c8",
            "emphasis": "#f0ece6",
            "subtle": "#242220",
            "muted": "#302d2a",
            "border": "#4b4741",
            "ring": "rgba(200, 195, 185, .35)",
            "contrast": "#fff",
        },
    },
}
DEFAULT = "blue"
KEYS: tuple[str, ...] = tuple(THEMES)

# 导航为深色底色（主栏白字）的主题；登录背景同样偏深，品牌文字需要反白
DARK_NAV = frozenset({"blue", "ink"})


def valid(key: str | None) -> bool:
    return (key or "").strip() in THEMES


def theme(key: str | None) -> dict:
    return THEMES.get((key or "").strip(), THEMES[DEFAULT])


_TOKEN_FIELDS = (
    # 链接/激活态在暗色下用更亮的 fg，实心底（--bs-primary-bg）保持中深强调色
    ("--bs-primary-base", "primary", "fg"),
    ("--bs-primary-bg", "primary"),
    ("--bs-primary-fg", "fg"),
    ("--bs-primary-fg-emphasis", "emphasis"),
    ("--bs-primary-bg-subtle", "subtle"),
    ("--bs-primary-bg-muted", "muted"),
    ("--bs-primary-border", "border"),
    ("--bs-primary-focus-ring", "ring"),
    ("--bs-primary-contrast", "contrast"),
    ("--app-navbar-gradient", "gradient"),
    ("--app-nav-fg", "nav_fg"),
    ("--app-nav-hover", "nav_hover"),
    ("--app-nav-active", "nav_active"),
    ("--app-nav-badge", "nav_badge"),
    ("--app-nav-badge-border", "nav_badge_border"),
    ("--app-nav-outline-border", "nav_outline_border"),
    ("--app-nav-outline-border-hover", "nav_outline_border_hover"),
    ("--app-nav-outline-hover", "nav_outline_hover"),
    ("--app-nav-border", "nav_border"),
)


def token_style(key: str | None) -> str:
    """拼成可直接放到 `<html style>` 的 CSS 变量串（单一数据源，不另写 CSS 块）。

    所有颜色令牌都用 CSS `light-dark(浅色, 深色)` 输出：BS6 原生暗色模式通过
    `data-bs-theme="dark"` 切换 `color-scheme`，变量无需重复计算或脚本改写。
    """
    spec = theme(key)
    dark = spec["dark"]
    parts = []
    for token, field, *dark_field in _TOKEN_FIELDS:
        parts.append("%s: light-dark(%s, %s);" % (
            token, spec[field], dark[dark_field[0] if dark_field else field]))
    style = "".join(parts)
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
