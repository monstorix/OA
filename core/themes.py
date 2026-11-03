"""界面配色主题：用 BS6 的主题令牌（`--bs-primary-*` + 导航渐变）实现换肤。

- 主题集合固定（天蓝 + 登录页那四套渐变的深色化版本）；
- 全站默认由站点设置指定（`site.theme`）；
- 每个账号可在「我的资料」里覆盖自己的配色（存 `site_settings.theme_user_<uid>`）；
- 普通用户只能选预设，不能上传背景（上传仅限「站点设置」）。

渲染方式：`<html data-theme="..." style="--bs-primary-base:...">`，一处覆盖即有全局效果；
app.css 里导航栏用的是 `var(--app-navbar-gradient)`，所以换主题时导航同步变。
"""

from __future__ import annotations

from core.models import SiteSetting

USER_PREFIX = "theme_user_"

# 每套主题：按钮/链接的 primary 令牌 + 导航渐变（导航上永远是白字，渐变末端要够深）
THEMES: dict[str, dict] = {
    "blue": {
        "label": "天蓝（默认）",
        "primary": "#1d5caf",
        "emphasis": "#164a8c",
        "subtle": "#e8eff9",
        "muted": "#d5e2f5",
        "border": "#b9cfe9",
        "ring": "rgba(29, 92, 175, .35)",
        "gradient": "linear-gradient(135deg, #1a5fb4 0%, #3584e4 60%, #62a0ea 100%)",
        "swatch": "linear-gradient(135deg, #1a5fb4, #62a0ea)",
    },
    "sky": {
        "label": "晨雾蓝",
        "primary": "#1f5f93",
        "emphasis": "#17496f",
        "subtle": "#e9f2fa",
        "muted": "#d6e7f6",
        "border": "#b7d2ea",
        "ring": "rgba(31, 95, 147, .35)",
        "gradient": "linear-gradient(135deg, #1f4e79 0%, #2a628f 55%, #2e6da4 100%)",
        "swatch": "linear-gradient(155deg, #eef6ff, #bcd8f7)",
    },
    "ink": {
        "label": "墨色",
        "primary": "#334155",
        "emphasis": "#1f2a3a",
        "subtle": "#eef1f5",
        "muted": "#e0e5ec",
        "border": "#c3cbd6",
        "ring": "rgba(51, 65, 85, .35)",
        "gradient": "linear-gradient(135deg, #243449 0%, #141c2b 60%, #0b1020 100%)",
        "swatch": "linear-gradient(155deg, #243449, #0b1020)",
    },
    "warm": {
        "label": "暖阳",
        "primary": "#9a4f0b",
        "emphasis": "#7a3d08",
        "subtle": "#fdf1e3",
        "muted": "#f9e2c6",
        "border": "#ecc79b",
        "ring": "rgba(154, 79, 11, .35)",
        "gradient": "linear-gradient(135deg, #7c3f0a 0%, #9a4f0b 55%, #b45309 100%)",
        "swatch": "linear-gradient(155deg, #fff8ef, #ffd9ae)",
    },
    "paper": {
        "label": "新闻纸",
        "primary": "#57534e",
        "emphasis": "#3f3b37",
        "subtle": "#f4f3f0",
        "muted": "#eae8e3",
        "border": "#d6d3cd",
        "ring": "rgba(87, 83, 78, .35)",
        "gradient": "linear-gradient(135deg, #3f3b37 0%, #4a453f 55%, #57534e 100%)",
        "swatch": "linear-gradient(155deg, #f8f8f6, #ecebe5)",
    },
}

DEFAULT = "blue"
KEYS: tuple[str, ...] = tuple(THEMES)


def valid(key: str | None) -> bool:
    return (key or "").strip() in THEMES


def theme(key: str | None) -> dict:
    return THEMES.get((key or "").strip(), THEMES[DEFAULT])


def token_style(key: str | None) -> str:
    """拼成可直接放到 `<html style>` 的 CSS 变量串（单一数据源，不另写 CSS 块）。"""
    spec = theme(key)
    return (
        "--bs-primary-base: {primary};"
        "--bs-primary-bg: {primary};"
        "--bs-primary-fg: {primary};"
        "--bs-primary-fg-emphasis: {emphasis};"
        "--bs-primary-bg-subtle: {subtle};"
        "--bs-primary-bg-muted: {muted};"
        "--bs-primary-border: {border};"
        "--bs-primary-focus-ring: {ring};"
        "--app-navbar-gradient: {gradient};"
    ).format(spec=spec, **spec)


def options() -> list[dict]:
    return [
        {
            "key": key,
            "label": spec["label"],
            "swatch": spec["swatch"],
            "gradient": spec["gradient"],
            "emphasis": spec["emphasis"],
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
