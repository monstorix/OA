# 22 · Bootstrap 6 Alpha2 升级与样式复核

- 完成时间：2026-12-07
- 升级路径：`6.0.0-alpha.1` → `6.0.0-alpha.2`
- 官方发布：<https://github.com/twbs/bootstrap/releases/tag/v6.0.0-alpha.2>
- 官方参考：<https://getbootstrap.com/llms-full.txt>
- 范围：`static/vendor/bootstrap6/`、`templates/base_bs6.html`、`static/app.css`、
  使用数字列/时长列的模板

## 1. 资产与缓存

Alpha2 的 npm 版本号是 `6.0.0-alpha.2`（带点），不是 `alpha2`。本次归档：

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `bootstrap.min.css` | 418457 | `d0120ad0f5c4dbe2d4d9b2728746c47b035116ba0570c6688cd798d9deaa4304` |
| `bootstrap.bundle.min.js` | 268398 | `a7d7603683cab1987b00eba0b4ed9a16c4873ec238b190c7022b39f3743f31b2` |

新增 `static/vendor/bootstrap6/VENDOR.json`，记录包名、版本、许可证、来源和
文件指纹；`tests/test_vendor_bootstrap.py` 做离线门禁。

`base_bs6.html` 的 CSS/JS 引用补 `?v={{ asset_version }}`。`asset_version`
取 static 下 CSS/JS 的最新 mtime，vendor 更新后会换 URL，避免浏览器继续用
Alpha1 的 7 天静态缓存。

## 2. Alpha2 对本项目的影响

### 2.1 Flexbox 栅格改为原生 `gap`

Alpha1 的 `.row` 依赖负 margin + 列 padding；Alpha2 改为 `gap`。
本项目没有依赖 `.row` 负 margin 的自定义覆盖，`g-*` 档位在 Alpha2 中仍是
`g-1=.25rem / g-2=.375rem / g-3=.5rem / g-4=.75rem`，与当前页面使用的档位一致。
`.doc-edit > form > .row` 只负责 flex 伸展，不依赖 gutter 的负 margin。

### 2.2 Dialog/Drawer 关闭态

Alpha2 已把未打开的 `.dialog` / `.drawer` 设为 `display:none`，并在关闭动画
后才移除 `[open]`。因此删除了 `app.css` 里 Alpha1 时代的：

```css
.dialog:not([open]) { display: none; }
@media (max-width: 767.98px) {
  .drawer:not([open]) { display: none; }
}
```

`.dialog > form` 的纵向 flex 仍需保留：Alpha2 的基础规则没有替 `<form>`
承担 dialog 的 flex 上下文。

### 2.3 透明度工具类改名

Alpha2 把 `bg-10` / `fg-20` / `border-30` / `underline-40` 等改为
`bg-opacity-10` / `fg-opacity-20` / `border-opacity-30` / `underline-opacity-40`。
仓库扫描未发现旧类名使用，无需迁移。

### 2.4 新增能力

已采用：

- `.font-tabular-nums`：数字、时长、得分和 ID 列的数字等宽显示；
  覆盖稿件列表、检索、计分、串联单、模板/用户/标签列表和 API 令牌列表。

暂不采用：

- `.dialog-2xl`：现有预览/帮助弹窗没有 1440px 宽度需求；
- `.collapse-instant`：高级筛选需要保留原生开合过渡；
- `chip` / `Combobox` / `OTP` / `Stepper` / `Avatar` / `Datepicker` 等：
  当前业务没有对应场景，不为了“用新组件”增加交互复杂度；
- `.contains-inline`：项目没有使用 `.card-group` / `.list-group-horizontal`，
  不涉及 Alpha2 的容器查询静态化条件。

## 3. 样式实现复核

| 项目 | 结论 |
| --- | --- |
| 导航、按钮、徽标、表格、弹窗、抽屉、菜单 | 已使用 BS6 原生组件与语义变体（`btn-solid` / `theme-*` / `dialog` / `drawer` / `menu`） |
| `app.css` | 主要保留页面骨架、布局、业务状态和少量 BS6 尚未覆盖的补丁；没有自绘按钮/表格/弹窗外观 |
| `btn-check` 选中态 | 保留项目品牌色覆盖；Alpha2 仍使用 `:has()` + active 变体 |
| 响应式右栏 | 继续使用 BS6 原生 `md:drawer`，只保留桌面静态栏阴影/圆角清理 |
| 数字列 | 改用 Alpha2 原生 `.font-tabular-nums`，不再新增自绘 tabular 规则 |
| 旧透明类/移除类 | 未使用；`tests/test_frontend_bs6.py` 通过 |

## 4. 验证

```text
python3 -m pytest tests/test_vendor_bootstrap.py tests/test_frontend_bs6.py -q
# 8 passed

python3 -m pytest -q
# 228 passed, 1 skipped
```

仍需在浏览器强刷后确认：

- 列表页 `.row.g-*` 的横向对齐；
- 对话框打开/关闭、移动端抽屉、桌面静态右栏；
- 计分/时长输入框的数字对齐；
- `/static/vendor/bootstrap6/bootstrap.min.css` 与 `.js` 的 `?v=` 版本变化。

## 5. 后续更新流程

1. 从 npm/jsDelivr 下载目标版本 dist 的 `bootstrap.min.css` 与
   `bootstrap.bundle.min.js`；
2. 更新 `VENDOR.json` 的版本、字节和 SHA-256；
3. 跑 `tests/test_vendor_bootstrap.py` 与 `tests/test_frontend_bs6.py`；
4. 浏览器强刷，检查 row gap、dialog/drawer、数字列和静态缓存；
5. 原子提交 vendor、模板和本文档。
