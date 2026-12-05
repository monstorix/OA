# 21 · WangEditor-Next 版本研判与更新机制

- 日期：2026-12-06
- 仓库：`/home/monstorix/Git/OA`
- 结论：本地 vendor 从 **6.4.1** 升到上游最新 **6.7.1**；新增可重复执行的
  `tools/vendor_wangeditor.py`，并把编辑页样式表改为纯本地引用。

## 1. 现状核对

编辑页使用 `@wangeditor-next/editor`（社区维护的 wangEditor 分支），不是早期的
`wangeditor` 5.x 包。迁移时把 npm 产物固化进了仓库：

| 本地文件 | npm 包内路径 | 6.4.1 校验 |
| --- | --- | --- |
| `static/vendor/wangeditor/index.js` | `dist/index.js` | sha256 `78dfa3bd…`，732,762 B |
| `static/vendor/wangeditor/style.css` | `dist/css/style.css` | sha256 `84992987…`，77,460 B |

用 npm 官方 tarball 逐字节比对，确认本地文件**就是 6.4.1 的发布产物**，没有二次改动。
此前的静态检查（`check_static` / `test_deploy_probe` 等）只验证“引用是否存在”，
没有版本来源、校验和与更新入口，因此上游更新后无法安全跟进。

## 2. 上游版本差异（6.4.1 → 6.7.1）

上游 npm `latest` 为 **6.7.1**（2026-12-01 发布）。这期间没有声明破坏性变更，
也没有内容 schema 迁移；6.5.0 明确说明继续留在 6.x 产品线。重要变更：

| 版本 | 重要更改 | 对本项目的影响 |
| --- | --- | --- |
| 6.4.3 | 构建链切换到 tsdown/Rolldown，保留 ESM/UMD/CSS/多入口产物 | 产物变小（6.7.1 的 `index.js` 为 647,922 B，约 −11.6%）；入口与全局名不变 |
| 6.5.0 | Slate 支持扩到 `^0.124.0 \|\| ^0.126.2`；内置 nanoid ≥ 5.1.16（修复尺寸异常 DoS 与整数溢出）；插入图片后光标落到图片后的文本；React 受控值修复 | 安全与稳定性收益；本项目不走 React 封装 |
| 6.5.1 | 程序化 `setHtml` 不再把失焦编辑器拉回焦点（移动端不弹软键盘）；表格 `col` 空元素序列化修复 | 移动端编辑页、粘贴表格更稳 |
| 6.5.2 | 纯表格文档 `setHtml(getHtml())` 多轮往返稳定；嵌套表格粘贴保留结构 | 稿件富文本往返更可靠 |
| 6.6.0 | 图片支持 `loading="lazy\|eager"`；新增 `MENU_CONF.uploadImage.insertAsBlock`；图片尺寸弹窗与块级图片空段落修复 | 本项目隐藏图片菜单，影响有限 |
| 6.6.1 | ESM/UMD 产物保留 Snabbdom JSX 工厂，修复 float-image 等模块的 `jsx is not defined` | 构建产物完整性修复 |
| 6.6.2 | 修复 HTML 实体转义/解析的重复解码，`getHtml`/`setHtml`/代码块可往返保留字面量实体 | **与本项目最相关**：稿件粘贴、清洗、保存往返更可靠 |
| 6.7.0 | 视频保留 `autoplay`/`loop`/`muted`/`playsinline`/`preload`/`controlslist` 等属性；新增 `MENU_CONF.insertVideo.attributes` | 本项目隐藏视频菜单，影响有限 |
| 6.7.1 | 修复依赖后的整组包发布，无用户可见变更 | 作为稳定落点 |

**兼容性结论**：编辑页依赖的 `window.wangEditor.createEditor` /
`createToolbar`、`config.MENU_CONF.fontSize.fontSizeList`、`excludeKeys`
均未变化；UMD 全局名仍为 `wangEditor`。已用 6.7.1 产物做本地门禁校验，
并在下方记录验证结果。

## 3. 更新机制

### 3.1 版本清单

`static/vendor/wangeditor/VENDOR.json` 记录：

- npm 包名、版本、registry、上游仓库、许可证；
- 每个本地文件的来源路径、字节数、sha256；
- 更新时间。

`LICENSE` 也一并 vendor，满足 MIT 许可的随附要求。

### 3.2 维护脚本

`tools/vendor_wangeditor.py`（仅标准库，无新增依赖）：

```bash
cd /home/monstorix/Git/OA

# 1) 看上游最新版，并校验本地文件是否与清单一致
python3 tools/vendor_wangeditor.py check

# 2) 升到 latest（默认），或指定版本
python3 tools/vendor_wangeditor.py update
python3 tools/vendor_wangeditor.py update --to 6.7.1
python3 tools/vendor_wangeditor.py update --to 6.4.1   # 即回滚

# 3) 只看计划，不写文件
python3 tools/vendor_wangeditor.py update --to 6.7.1 --dry-run

# 4) 离线校验：文件指纹 + 模板不得再引用编辑器 CDN
python3 tools/vendor_wangeditor.py verify
```

退出码：`0` 正常；`1` 有更新或本地文件与清单不一致；`2` 网络/参数错误。

安全措施：

1. 从 npm registry 读取版本元数据，按 `dist.integrity`（sha512-base64）校验 tarball；
2. 只解包 `dist/index.js`、`dist/css/style.css`、`LICENSE`，不执行安装脚本；
3. 轻量内容断言：JS 必须含 `createEditor`/`createToolbar`/`wangEditor`，
   CSS 必须含 `--w-e-textarea-bg-color`；
4. 先写临时文件再 `os.replace` 原子替换；任一步失败自动恢复更新前的全部文件；
5. 更新后重算 sha256 写入清单，`verify` 与 pytest 双重把关。

### 3.3 门禁测试

新增 `tests/test_vendor_wangeditor.py`（unit，默认运行，不联网）：

- `VENDOR.json` 的包名、语义化版本、许可证；
- `index.js` / `style.css` / `LICENSE` 的存在、大小、sha256 与清单一致；
- 模板中不得出现 `cdn.jsdelivr.net/npm/@wangeditor-next` 或 `unpkg.com` 等编辑器 CDN；
- 编辑页必须引用本地 `vendor/wangeditor/index.js` 与 `style.css`。

### 3.4 回滚

- 优先用脚本回滚：`python3 tools/vendor_wangeditor.py update --to 6.4.1`，
  会重新下载并核对官方产物，不依赖本地旧文件。
- 也可用 Git：`git checkout -- static/vendor/wangeditor templates/docs/form.html`。
- 版本清单与文件始终同一次提交，避免“文件升了、清单没升”。

## 4. 本次落地结果

- 已执行 `update --to 6.7.1`：`index.js` sha256 `ded228d8…`（647,922 B）、
  `style.css` sha256 `c942460a…`（77,460 B）、`LICENSE` 已归档。
- 编辑页样式表原先硬编码 `@wangeditor-next/editor@6.4.1` 的 jsDelivr CSS
  （失败才回退本地），与“只用本地 vendor”的约定相悖，也导致升级后 JS/CSS
  版本错位；现改为纯本地 `vendor/wangeditor/style.css`，不再请求 CDN。
- 验证：
  - `python3 tools/vendor_wangeditor.py verify` 通过；
  - `python3 -m pytest tests/test_vendor_wangeditor.py tests/test_frontend_bs6.py -q` 通过；
  - 默认测试集回归通过（见提交记录）。

## 5. 后续约定

- 每次改动编辑页编辑器功能前，先跑 `check`；升级后至少跑本文件的离线门禁与
  `tests/test_frontend_bs6.py`。
- 若上游出现大版本或破坏性变更，先在本文件补充研判，再决定是否跨大版本。
- 其他 vendor 资源（Bootstrap 6、PDF.js、dmp）目前仍是手工归档；如需统一，
  可按本脚本的清单/校验/原子替换模式扩展，但不在本次范围内。
