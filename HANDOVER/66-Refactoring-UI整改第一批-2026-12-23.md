# 66-Refactoring UI 整改第一批：设计基线、触控与可访问性（2026-12-23）

按 `65-Refactoring-UI设计复审报告` 的整改路线，先完成第一批（P0 基础系统与移动触控）。

## 已完成

### 1. 全局设计尺度令牌

在 `static/app.css` `:root` 增加统一尺度令牌：

- 字号：`--ui-font-xs: .75rem` 起步，直至 `--ui-font-2xl: 1.5rem`；
- 间距：4/8 阶梯 `--ui-space-1/2/3/4/6/8/12`；
- 圆角：`--ui-radius-sm/md/lg/pill`；
- 浮层阴影：`--ui-shadow-overlay`。

### 2. 消除低于 12px 的核心界面字号

- 将 `app.css` 中 40 条低于 12px 的 `font-size` 统一提升到 `var(--ui-font-xs, .75rem)`；
- 设计器 17 条、安装指引 2 条低于 12px 的声明同步提升；
- 新增前端门禁测试：核心 CSS 不允许出现 `< .75rem` 字号。

### 3. 移动端触控目标

- 在粗指针设备（`@media (pointer: coarse)`）下：
  - 主要按钮、图标按钮、表单控件、页头返回按钮保证至少 44px 触控高度；
  - 设计器的 tab、宽度切换、素材 chip、检查器选项、图层项与链接按钮保证 44px；
  - 主题浏览/我的资料中的配色瓷片、表单选项与 OAuth/summary 折叠入口保证 44px；
  - 触控屏下恢复紧凑列表行内操作的文字标签，不再只显示图标。
- 保留桌面端紧凑密度，不把所有页面整体放大。

### 4. 可访问性基础

- 新增全局 `:focus-visible` 焦点环，覆盖链接、按钮、表单控件、summary、tabindex 元素；导航与深色登录背景上使用白色焦点环；配色瓷片通过 `:has(input:focus-visible)` 显示焦点；
- 设计器、指引页补充自绘控件焦点样式；
- 增加全局 `@media (prefers-reduced-motion: reduce)` 规则，压缩动画/过渡；
- 前端静态门禁校验焦点、粗指针与减少动效规则存在。

### 5. 局部令牌接回站点主题

- `publish_designer.css`：`--ds-*` 映射到 `--bs-border-color`、`--bs-primary-*`、`--bs-fg-*`、`--bs-danger-fg`、`--bs-success-fg`；
- `publish_guide.css`：`--pg-*` 映射到站点表面、边框、文字与主色令牌；
- `publish_styles.css`：`--pub-*` 映射到站点表面、边框与静音文字令牌。
- 设计器/指引/主题列表已能跟随站点或用户主题变化，不再固定硬编码蓝色。

## 验证

- 前端静态门禁 `33 passed`（含新增字号/可访问性规则检查）；
- 编发主题相关集成测试 `11 passed`；
- 核心 CSS 低于 12px 字号检查为 0；`@media (pointer: coarse)`、`:focus-visible`、`@media (prefers-reduced-motion: reduce)` 已全部落地。

## 下一批

按报告路线继续第二批：

1. 默认美学与品牌人格：收敛默认主题渐变，明确正式克制的采编工具人格；
2. 移动端一级导航：由长抽屉改为 3–5 个核心入口与分组切换；
3. 页面容器最大宽度与宽屏行长约束。
