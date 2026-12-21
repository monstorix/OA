"""权限目录：v2 的授权单位是「权限」，不是「角色」。

背景：旧库 `urole` 存中文角色名，旧站用角色分支做硬编码判断；新栈改为：

- **权限目录**固定（本文件 `CATALOG`），代码按权限键判定能力；
- **身份组**（admin/editor/reporter + 任意自定义组）由管理员在页面上勾选权限，
  已迁入 Django 原生 `auth_group` / `auth_permission` 表；
- `encode_mask` / `decode_mask` 仅保留为旧配置迁移/诊断工具，不再作为存储格式。

权限键一旦发布就不要改名；新增权限只允许**追加到末尾**，保持与历史迁移兼容。
"""

from __future__ import annotations

# (权限键, 中文名, 分组标题) —— 顺序即位掩码下标，只能追加
CATALOG: tuple[tuple[str, str, str], ...] = (
    ("docs.view", "查看稿件库", "稿件"),
    ("docs.create", "新建稿件", "稿件"),
    ("docs.edit.own", "编辑本人参与/上稿的稿件", "稿件"),
    ("docs.edit.any", "编辑任意稿件", "稿件"),
    ("docs.delete", "删除稿件", "稿件"),
    ("docs.review", "审稿（通过/不通过）", "稿件"),
    ("docs.export", "导出/下载稿件", "稿件"),
    ("docs.tag", "批量挂接标签", "稿件"),
    ("search.use", "稿件检索", "检索与可见范围"),
    ("scores.view", "查看稿件计分", "计分"),
    ("scores.edit", "编辑稿件计分", "计分"),
    ("docform.use", "审播单：拣选/打印/导出", "单据"),
    # 已退役：键与下标保留仅用于旧位掩码解码，见 RETIRED_KEYS / 迁移 0033。
    ("docform.meta", "审播单输出（已退役，兼容位保留）", "单据"),
    ("rundown.use", "串联单：查看/打印/导出", "单据"),
    ("rundown.edit", "串联单：编排与删除", "单据"),
    ("tags.manage", "标签库维护", "资源"),
    # 已退役：旧稿批量归类统一走 docs.tag，键与下标保留仅用于旧位掩码解码。
    ("tags.attach", "旧稿批量归类（已退役，兼容位保留）", "资源"),
    ("templates.manage", "模板工作台", "资源"),
    ("users.manage", "账号管理", "系统"),
    ("roles.manage", "权限设置", "系统"),
    ("site.manage", "站点设置", "系统"),
    # 迁移页已退役（能力仅由 manage.py migratelegacy 提供）；键与顺序必须保留，
    # 否则后续权限的位掩码下标会整体偏移。
    ("migrate.run", "迁移体检（已停用）", "系统"),
    ("sysinfo.view", "管理概览", "系统"),
    # —— 检索可见范围（追加在末尾，位掩码下标不变）——
    ("search.scope.group", "可阅读本组同事的稿件（检索、扩展接口、计分）", "检索与可见范围"),
    ("search.scope.all", "可阅读全部稿件（检索、扩展接口、计分）", "检索与可见范围"),
    # —— 回收站与存储池（只能追加到末尾）——
    ("docs.recycle.view", "查看稿件回收站", "稿件"),
    ("docs.recycle.restore", "从回收站恢复/彻底删除稿件", "稿件"),
    ("docs.archive.manage", "批量归档/还原稿件（存储池）", "稿件"),
    # —— API 令牌（只能追加到末尾）——
    ("api.manage", "API 与授权管理", "系统"),
    # —— 审核流程配置（只能追加到末尾）——
    ("review.manage", "审核流程配置", "系统"),
)

# 已退役的兼容权限键：保留在 CATALOG 中仅用于旧位掩码解码，不进入有效权限集、
# 权限页、默认身份组或后端守门；迁移 0033 把已有组的权限迁到替代键并删除授权行。
RETIRED_KEYS: frozenset[str] = frozenset({"docform.meta", "tags.attach"})

# 目录版本：只增不减。旧配置（位掩码里没有新权限）在 rbac 里按 UPGRADE_GRANTS 回填一次
CATALOG_VERSION = 6

# 目录版本升级时，为内置组补授的权限（不覆盖管理员已做的其它调整）
UPGRADE_GRANTS: dict[int, dict[str, set]] = {
    5: {
        # 审核流程配置从 roles.manage 拆出；旧库由迁移 0031 给所有
        # 原拥有 roles.manage 的身份组（含自定义组）补授，此处保证全新库种子一致。
        "admin": {"review.manage"},
    },
    4: {
        # API 令牌涉及对外访问，默认只给管理员；编辑可在权限页按需勾选
        "admin": {"api.manage"},
    },
    3: {
        # 回收站/归档默认仅 admin（已列入 EDITOR_ONLY，editor 无需回填）
        "admin": {"docs.recycle.view", "docs.recycle.restore", "docs.archive.manage"},
    },
    2: {
        "admin": {"search.scope.group", "search.scope.all"},
        "editor": {"search.scope.group", "search.scope.all"},
    },
}

PERM_KEYS: tuple[str, ...] = tuple(item[0] for item in CATALOG)
PERM_LABELS: dict[str, str] = {item[0]: item[1] for item in CATALOG}
PERM_GROUPS: dict[str, str] = {item[0]: item[2] for item in CATALOG}
ALL_PERMS: frozenset[str] = frozenset(PERM_KEYS) - RETIRED_KEYS

EDITOR_ONLY = frozenset({
    "users.manage", "roles.manage", "site.manage", "migrate.run", "sysinfo.view",
    "docs.recycle.view", "docs.recycle.restore", "docs.archive.manage", "api.manage",
    "review.manage",
})

# 默认身份组：与迁移前的行为一一对应（管理员全权 / 编辑除系统管理外全权 / 记者最小集）
DEFAULT_GROUPS: dict[str, dict] = {
    "admin": {"label": "管理员", "perms": set(ALL_PERMS), "builtin": True},
    "editor": {"label": "编辑", "perms": set(ALL_PERMS - EDITOR_ONLY), "builtin": True},
    "reporter": {
        "label": "记者",
        "perms": {"docs.view", "docs.create", "docs.edit.own", "docs.export",
                  "search.use", "scores.view",
                  "search.scope.group", "search.scope.all"},
        "builtin": True,
    },
}

def encode_mask(perms) -> str:
    """权限集合 → 36 进制位掩码字符串（空集合返回 "0"）。"""
    value = 0
    for perm in perms:
        if perm in PERM_KEYS:
            value |= 1 << PERM_KEYS.index(perm)
    if value == 0:
        return "0"
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = []
    while value:
        value, rem = divmod(value, 36)
        out.append(digits[rem])
    return "".join(reversed(out))


def decode_mask(mask: str) -> set[str]:
    """36 进制位掩码 → 权限集合（非法输入按空处理）。"""
    mask = (mask or "").strip().lower() or "0"
    try:
        value = int(mask, 36)
    except ValueError:
        return set()
    return {
        perm for index, perm in enumerate(PERM_KEYS) if value & (1 << index)
    }
