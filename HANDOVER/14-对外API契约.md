# 14 · 对外 API 契约（v1 · 已实现）

- 状态：**v1 只读已落地**（2026-11-06）；**v1.3 Token 行级可见范围与编辑/轮换已实现**（2026-12-03）；**v1.4 串联单列表与字典端点已实现**（2026-12-06）；**v1.5 审核增量字段已返回**（2026-12-19）；**v1.6 扩展主题/渲染接口与标题搜索已实现**（2026-12-21）；**v1.7 个人访问令牌（PAT）自助签发与按组实时范围已实现**（2026-12-21）；**v1.8 内容编发中立路径（/themes、/render）与旧路径兼容别名已实现**（2026-12-21）；**v1.9 OAuth 2.0（设备码 + 授权码/PKCE）与用户已授权应用已实现**（2026-12-21）；**v1.9+ 授权目录收口与 OAuth 应用网页管理已实现**（2026-12-22）
- 范围：v1 **只读**；不提供写入、上传、删除；字幕时间码由本地客户端保存
- 依赖：PostgreSQL 18 + Django 原生栈已就绪；鉴权不复用网页 Cookie
- 实现：`core/api/`（`auth.py` / `http.py` / `text.py` / `tokens.py` / `views.py`）、`core/api_urls.py`、
  `core/semantic_rules.py` + `config/semantic_rules.toml`（可插拔语义规则）、
  `core/api_docs.py`（公开说明页 + OpenAPI）、`core/migrations/0005_api_token.py`、
  `manage.py apitoken`、`core/apitoken_views.py`（管理页）

## 1. 设计原则

- 版本写在路径里：`/api/v1/…`；破坏性变更才升 v2。
- 统一响应信封，便于客户端统一处理：

```json
{ "ok": true, "data": { }, "meta": { } }
{ "ok": false, "error": { "code": "invalid_param", "message": "page_size 必须是 1-100" } }
```

- 时间一律 `Asia/Shanghai` 的 `YYYY-MM-DD HH:MM:SS`（与站内口径一致）。
- 分页用页码 + 固定排序；增量同步用 `updated_since`（基于 `doc.modtime`）+ `id` 游标。
- 内容默认按 `htmlsan` 白名单清洗后输出；不接受未清洗的原始 HTML。
- 不含内部字段（`modder`、`DocTokens`、台账、权限位等）。

## 2. 鉴权

| 项 | 约定 |
| --- | --- |
| 头 | `Authorization: Bearer <token>` |
| 存储 | `api_token`：`id / name / token_hash / kind / user / scopes / data_scope / created_by / created_at / updated_at / last_used_at / expires_at / revoked`；授权变更写 `api_token_audit` |
| 类型 | `kind=service`（服务令牌，默认，旧数据不变）：不绑定用户，按固定 `scopes` + `data_scope`；`kind=pat`（个人访问令牌）：绑定 `OAUser`，`data_scope` 忽略，鉴权时按用户当前身份组权限实时推导可见范围 |
| 发放（服务令牌） | CLI `manage.py apitoken create --name 字幕制作 --scopes docs.read,docs.text`，或管理员在 **API 管理** 签发；**明文只显示一次** |
| 管理页（服务令牌） | 系统管理 → **API 管理**（权限 `api.manage`）：`/api-tokens/` 列表与吊销、`/api-tokens/new/` 签发、`/api-tokens/<id>/edit/` 编辑/轮换；与 CLI 共用 `core/api/tokens.py`，校验与口径完全一致 |
| 自助 PAT | 登录用户在「我的资料 → 个人访问令牌」（`/account/tokens/`）自助签发/轮换/吊销；可申请 scope 上限由网页端权限决定（`docs.read`/`docs.text`←`docs.view`、`docs.deleted.read`←`docs.recycle.view`、`rundowns.read`←`rundown.use`），每次请求实时取交集；稿件范围按 `core/scope.py` 的本人/本组/全站（随身份组变化），串联单按 `rundown.use`；默认 90 天、最长 365 天；**改密/强制下线不吊销**，账号停用/删除立即失效；管理员可在 API 管理查看并吊销，但不能编辑 PAT |
| OAuth 2.0 | 扩展走**设备授权码（RFC 8628）**：`POST /oauth/device_authorization` → 打开 `/oauth/device?user_code=…` 登录确认 → 轮询 `POST /oauth/token`；Web/桌面走**授权码 + PKCE（S256 强制）**：`GET/POST /oauth/authorize` → `POST /oauth/token`；`POST /oauth/revoke` 吊销。access 1 小时、refresh 30 天且每次轮换，旧 refresh 复用会吊销整条 family；同意时 scope = 客户端允许 ∩ 用户当前权限，请求时再实时取交集；用户可在「我的资料 → 已授权应用」（`/account/authorizations/`）撤销；客户端由管理员用 `manage.py oauthclient` 登记（预置公开客户端 `oa-content-bridge` 供扩展使用） |
| CSRF | API v1 只认 Bearer token，`api_endpoint` 统一 `csrf_exempt`；浏览器扩展的 `moz-extension://` / `chrome-extension://` origin 无需加入 `CSRF_TRUSTED_ORIGINS`，也不要把 Cookie 鉴权页面套用该装饰器；`/oauth/token`、`/oauth/device_authorization`、`/oauth/revoke` 同样 CSRF 豁免且仅对扩展 origin 放行 CORS；`/oauth/authorize`、`/oauth/device` 与授权页是 Cookie 会话页，保留 CSRF |
| 校验 | 只存 SHA-256 哈希；支持吊销与到期；`last_used_at` 按分钟节流更新（不让只读接口变成写接口） |
| 传输 | 纯内网 HTTP 可用；对外发版/跨网段仍应 HTTPS；不接受 query 传 token |
| Apache | mod_wsgi 必须设置 `WSGIPassAuthorization On`，否则 Django 收不到 `Authorization`，有效 token 也会 401 |
| 审计 | 每次请求记录 `client / path / status / ms`（logger `oa.api`），失败与 404 也记 |

> 鉴权实现为**端点装饰器**（`core/api/auth.py: api_endpoint`），只作用于 `/api/`，
> 不给网页端请求增加 token 查询；未使用全局中间件。

`scopes` 建议：`docs.read`（列表/元数据）、`docs.text`（正文）、
`docs.deleted.read`（回收站同步）、`rundowns.read`（串联单）。

**scope 与可见范围分开**：

- `scopes` 表示接口能力（能做什么）；
- `data_scope` 表示行级可见范围（能看哪些）；
- 管理页和 CLI 可修改 `scopes/data_scope/expires`，下一次请求立即生效；不改变明文；
- 管理页支持轮换明文（保持 id/权限/范围），旧明文立即失效；
- 权限变更写入 `api_token_audit`，不记录明文；
- 页面签发默认最小权限（稿件/串联单都未选条件即不可见），管理员显式选择
  “全站/全部”才放开；旧 token 迁移为全量。

`data_scope` 结构示例：

```json
{
  "version": 1,
  "docs": {
    "mode": "restricted",
    "reporter_ids": [12, 18],
    "tag_ids": [7],
    "types": [0, 1],
    "statuses": [1],
    "pool": [0]
  },
  "rundowns": {
    "mode": "restricted",
    "colnames": ["时政"],
    "ids": []
  }
}
```

同一字段内多值 OR，不同字段之间 AND；`mode=all` 为兼容旧 token 的全量范围。
`docs.deleted.read` 只控制 `include_deleted=1`，不控制普通读取。

> 说明：网页权限目录（`core/permissions.py`，Django auth_group/auth_permission 持久化）
> 是权威；API scope 只是面向外部凭据的能力投影，统一声明在 `core/authorization.py`
> 的 `SCOPE_SPECS`（`ALL_SCOPES`/`SCOPE_PERMISSIONS`/OpenAPI/表单/同意页均由它派生），
> 不要另起目录或把 scope 当作身份组直接勾选。API 不再默认全站，服务令牌按 token 的
> `data_scope` 过滤；未设置范围的旧 token 迁移为全量。`pool` 不填时不过滤冷热区，显式选择后才限制。
> 个人访问令牌（PAT，迁移 `0039_apitoken_kind_user`）不写 `data_scope`：
> 鉴权时有效 scope = 令牌申报 scope ∩ 用户当前网页权限，稿件范围走 `core/scope.py` 的
> `own/group/all`（组权限变化下一次请求立即生效），串联单要求 `rundown.use`；
> 因此 PAT 不能越权，也无需管理员逐人维护范围。旧 `api_token` 默认 `kind=service`。
> OAuth 2.0 access token 的有效 scope = 令牌声明 scope ∩ 客户端**当前** `allowed_scopes` ∩
> 用户当前网页权限（管理员在「API 管理 → OAuth 应用」或 CLI 收窄/停用客户端后，既有
> access token 下一次请求即时受限），数据范围同 PAT 按身份组实时推导。OAuth 应用登记、
> 密钥轮换、授权/令牌吊销在「API 管理 → OAuth 应用」网页完成（权限 `api.manage`），
> 操作写系统日志 `category=api`，不落密钥/令牌明文。

## 3. 端点

### 3.1 `GET /api/v1/docs`

| 参数 | 说明 |
| --- | --- |
| `page` / `page_size` | 默认 1 / 20，`page_size` ≤ 100 |
| `q` | 标题关键词（模糊匹配），最多 100 字 |
| `gjdata_from` / `gjdata_to` | 播出日期闭区间，`YYYY-MM-DD` |
| `status` / `type` / `reporter` / `tag` | 与站内筛选同义 |
| `updated_since` | `COALESCE(modtime, DocData) >=` 该时间（增量同步；历史稿件 `modtime` 为空时回落 `DocData`） |
| `include_deleted` | `1` 时包含回收站（同步删除用；返回 `deleted_at`） |
| `sort` / `dir` | `sort` 仅支持 `id`；`dir` 为 `asc`（默认）或 `desc`；`updated_since` 增量查询始终按 `COALESCE(modtime, DocData), id` 排序 |

`data`：

```json
{
  "items": [{
    "id": 10231,
    "title": "……",
    "gjdata": "2026-11-06",
    "status": 1,
    "review_stage": "编辑审核",
    "review_stage_order": 1,
    "review_round": 1,
    "review_outdated": false,
    "type": 0,
    "reporter": {"id": 12, "name": "张三"},
    "tags": [{"id": 7, "name": "专栏A", "kind": 3}],
    "ver": 3,
    "updated_at": "2026-11-06 09:12:00",
    "deleted_at": null,
    "content_url": "/api/v1/docs/10231/content",
    "paragraphs_url": "/api/v1/docs/10231/content?format=paragraphs"
  }]
}
```

分页信息放在信封的 `meta`：

```json
{"ok": true, "data": {"items": []}, "meta": {"page": 1, "page_size": 20, "total": 128, "pages": 7}}
```

`updated_at` 取 `modtime`，为空时回落 `DocData`（与增量口径一致）；审核操作（通过/未通过/
状态更正等）也会更新 `modtime`，因此增量同步能拿到审核状态变化后的稿件。

**审核增量字段（v1.5，2026-12-19）**：`docs` 列表、`docs/{id}` 详情与 `content` 元数据
均返回以下字段；`status` 仍保持聚合值 `0`（未通过）/`1`（通过）/`2`（未通过待改），
不因多阶段流程改变枚举：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `review_stage` | string | 当前审核阶段名称；终审通过/未通过后为最后阶段 |
| `review_stage_order` | int | 当前审核阶段序号 |
| `review_round` | int | 审核轮次，重新提交后递增 |
| `review_outdated` | bool | 通过后正文已改稿（`ver > review_approved_ver`），等待复审确认 |

### 3.2 `GET /api/v1/docs/{id}`

元数据同 `items[]` 单条（含上述审核增量字段）；额外返回 `etag`（`ver` + `modtime`/`DocData` 摘要），供客户端做条件请求。
`include_deleted=1` 时可读取回收站稿件，否则 404。

### 3.3 `GET /api/v1/docs/{id}/content`

| 参数 | 说明 |
| --- | --- |
| `format` | `html`（默认，已清洗）/ `plain`（保留换行与空格）/ `paragraphs` |
| `sync` | `1` 时把同期声/现场声段标为 `kind=sync` / `kind=scene`（默认开启；`0` 时 `kind` 全部按 `normal`，但 `role` 仍保留） |
| `include_deleted` | 同详情，`1` 时可取回收站稿件正文 |

`sync` 的识别口径（2026-11-06 拍板）：**段首**匹配 `【同期声】`、`【同期声：】`、
`（同期声）`、`(同期声)`、`同期声：`、`同期声:`；段中出现的标注不算。
v1.1 增加现场声：段首 `【现场声】`、`【现场声：】`、`（现场声）`、`(现场声)`、
`现场声：`、`现场声:`，对应 `kind=scene`、`role=scene`。

另外兜底识别 `【同期声 职务 姓名：内容】`、`【现场声 记者 张三：机器轰鸣】`
这类未使用完整标签的写法；`marker` 返回标签前缀（到冒号或右括号），内容仍保留在
`text` 中，客户端可自行去掉 `marker` 后断句。内容编发渲染接口 `POST /api/v1/render`
在 `strip=1` 时默认 `info_mode=speaker`：剥离标签外壳与配对尾括号，但保留此类完整标记中的
职务、姓名及冒号（输出如 `职务 姓名：内容`）；`info_mode=content` 仅保留正文内容；
`strip=0` 保留完整标记原文。所有段首规则都在
`config/semantic_rules.toml`，可用 `OA_SEMANTIC_RULES` 指向另一份规则文件，
修改后下一次请求自动生效，不需要改 Python 或重启。

`paragraphs` 返回按块级标签切分的段落，不把整篇压成一行。正文响应同时带稿件元数据与 `etag`：

```json
{
  "id": 10231,
  "title": "……",
  "gjdata": "2026-11-06",
  "status": 1,
  "review_stage": "编辑审核",
  "review_stage_order": 1,
  "review_round": 1,
  "review_outdated": false,
  "ver": 3,
  "updated_at": "2026-11-06 09:12:00",
  "etag": "1a2b3c4d5e6f7788",
  "format": "paragraphs",
  "paragraphs": [
    {"index": 1, "text": "【导语】主持人：今天上午……", "kind": "normal", "role": "lead", "marker": "【导语】"},
    {"index": 2, "text": "【同期声】现场施工画面……", "kind": "sync", "role": "sync", "marker": "【同期声】"},
    {"index": 3, "text": "【现场声】机器轰鸣……", "kind": "scene", "role": "scene", "marker": "【现场声】"},
    {"index": 4, "text": "记者/张三", "kind": "normal", "role": "signature", "marker": ""}
  ]
}
```

字段口径：

- `kind`：`normal`（正文/解说）/ `sync`（同期声）/ `scene`（现场声）；
- `role`：`lead`（导语）/ `body`（正文）/ `sync` / `scene` / `signature`（末尾署名，字幕应跳过）；
- `marker`：段首标签原文，没有则为空串；客户端用它从 `text` 去掉标签后再断句；
- 署名只检查末尾 1–2 段，避免正文中的“记者了解到……”被误判。

> 注意：`DocPlain` 生成列会去掉全部空白，**不能**直接作为字幕文本；`plain` / `paragraphs`
> 必须在请求时按块级标签剥离并保留空白。

#### 标题行过滤

粘贴进 WangEditor 的稿件常把标题作为正文第一行。API 返回 `html` / `plain` /
`paragraphs` 时，都会先按 `config/semantic_rules.toml` 的 `[title]` 规则比较
`DocTitle`，去掉开头重复的标题块：

- 只检查开头 `max_leading_blocks` 个非空块，默认 2；
- 默认容忍 `【标题】` / `标题：` 前缀、全角空格和大小写；
- 不删除正文后面的同名句子；
- 规则可以关闭或调整，不需要改代码。

打印侧：模板只有包含 `{title}` 或 `{doc_title}`（`title.tokens` 可配置）时，
才隐藏正文里重复的标题段；没有标题令牌的模板保留正文原标题，避免误删。
网页稿纸回退与 `html_to_docx` 始终只输出一个标题。

### 3.4 `GET /api/v1/rundowns/{id}`

返回串联单头 + 条目（字段与站内一致）：

```json
{
  "id": 88, "rdate": "2026-11-06", "title": "晚间新闻", "status": 1,
  "status_key": "editing", "owner": "张三", "colname": "", "remark": "",
  "updated_at": "2026-11-06 18:10:00",
  "items": [{
    "id": 901, "sortno": 1, "item_type": 0, "doc_id": 10231,
    "colname": "本台消息", "title": "……", "display_title": "……",
    "reporter": "张三", "duration": "02:30", "planned_duration_seconds": 150,
    "source": "标准", "remark": "", "updated_at": "2026-11-06 18:00:00",
    "doc": {"id": 10231, "title": "……", "status": 1, "status_text": "已通过",
            "review_stale": false, "deleted": false}
  }]
}
```

`display_title` 为节目展示标题（`title` 同值），打印前缀由输出投影生成；
`planned_duration_seconds` 为计划时长秒数；`doc` 为稿件当前摘要（自拟条目为 `null`）。
`status_key` 与 `status` 对应：0 draft / 1 editing / 2 finalized / 3 broadcast / 4 archived；
`locked` 表示是否处于定稿锁定状态（定稿后默认锁定，需站内解锁才能继续编辑）。

### 3.5 v1.4 查找与字典端点

#### 3.5.1 `GET /api/v1/rundowns`

串联单列表，解决「只有详情、外部拿不到 id」的断点。

| 参数 | 说明 |
| --- | --- |
| `page` / `page_size` | 默认 1 / 20，`page_size` ≤ 100 |
| `rdate_from` / `rdate_to` | 播出日期闭区间，`YYYY-MM-DD` |
| `col` | 栏目名精确匹配 |
| `status` | 状态原值过滤（0 草稿 / 1 编排中 / 2 已定稿 / 3 已播 / 4 归档） |
| `owner` | 负责人姓名包含 |
| `kw` | 标题/栏目名包含，最多 50 字 |

排序固定 `rdate desc, id desc`；`data_scope.rundowns` 继续生效。
`data.items[]`：

```json
{
  "id": 88,
  "rdate": "2026-12-06",
  "title": "晚间新闻",
  "status": 1,
  "status_key": "editing",
  "colname": "时政",
  "owner": "张三",
  "item_count": 12,
  "updated_at": "2026-12-06 18:10:00",
  "detail_url": "/api/v1/rundowns/88"
}
```

不返回 `creator_name`、`template_code` 等内部或人员字段。

#### 3.5.2 `GET /api/v1/rundown-cols`

栏目字典，scope `rundowns.read`；只返回 `id/name/sortno`，不暴露模板映射。
token 的 `data_scope.rundowns` 受限时，只返回可见串联单涉及的栏目。

#### 3.5.3 `GET /api/v1/tags`

标签字典，scope `docs.read`；只返回 `id/name/kind`，不暴露颜色。
`kind`：1 平台 / 2 类型 / 3 专栏（短期集中报道） / 4 栏目（长期节目栏目，与串联单栏目字典同源），可用 `?kind=` 过滤。
token 的 `data_scope.docs` 受限时，只返回可见范围内的标签。

#### 3.5.4 内容编发扩展接口（v1.6 引入，v1.8 中立路径）

- `GET /api/v1/themes`：scope `docs.read`；返回启用主题的 `key/label/builtin`，不返回内部 CSS/tokens。
- `POST /api/v1/render`：scope `docs.read` + `docs.text`；接收表单
  `doc_id`、`theme`（内置 slug 或 `custom:<id>`，空为自动匹配）、`strip`（默认 1）、
  `info_mode`（默认 `speaker`：清洗完整括号标记时保留同期声/现场声的职务、姓名及冒号；
  `content`：仅保留正文内容；`strip=0` 时忽略）、
  可选 `exclude_roles=lead|sync|scene|signature`、可选 `block_styles`（JSON 对象字符串，
  键为段落块 ID `b<N>`、值为 `style_catalog` 中的样式键，如 `{"b2":"sync","b5":"marker:同期声"}`，
  最多 500 项）、可选 `exclude_blocks`（JSON 数组字符串，列出不输出到 `body_html` 的段落块 ID，
  如 `["b3"]`，块仍返回在 `blocks` 并标记 `included:false`，最多 500 项）。返回：
  `title`、`body_html`、`theme{key,label,manual}`、`source{id,title,ver,updated_at}`、
  `blocks[{id,index,text,auto_style,auto_label,style_key,style_label,manual,overridable,included}]`、
  `style_catalog[{key,label,group,kind}]`、
  `stats{image_count,table_count,link_count,marker_count,marker_stripped,empty,block_count,manual_style_count,hidden_block_count}`。
  非法 JSON、未知段落块或未知样式键返回 400 `invalid_param`；不接收客户端任意正文/CSS，不写库；
  扩展再负责把标题/正文插入受支持的编辑器（当前公众号）。
- 旧路径 `GET /api/v1/wechat/themes`、`POST /api/v1/wechat/render` 作为兼容别名保留，
  响应头带 `Deprecation: true`，OpenAPI 标记 `deprecated`；新接入一律使用中立路径。

### 3.6 公共说明页与 OpenAPI

- `GET /api/`：开放 API 说明页，**不要求登录**；只展示契约与示例，不返回业务数据。
- `GET /api/openapi.json`：OpenAPI 3.0 描述，供客户端生成模型或做联调检查；同样不鉴权。
- 说明页与 OpenAPI 只描述 `/api/v1/`；实际操作仍必须带 Bearer token。
- 说明页设计目标：客户端开发者可在内网直接打开，按“列表 → 串联单 → 正文 → 段落语义”对接。

### 3.7 已移除：`GET /api/v1/docforms/{doc_id}`

旧端点的字段来自网页版式模板 `rowdef`。2026-11-09 拆除旧网页版式后，
该端点与 `docforms.read` scope 一并删除；审播单输出统一走 Word / Excel 文件模板。

## 4. 错误码

| HTTP | code | 场景 |
| --- | --- | --- |
| 400 | `invalid_param` | 参数类型/范围错误 |
| 401 | `unauthorized` | 缺 token / 过期 / 吊销 |
| 403 | `forbidden` | scope 不足 |
| 404 | `not_found` | 不存在、已删除（未带 `include_deleted`）或不可见 |
| 429 | `rate_limited` | 超过配额（**v1 未启用**，预留默认 60 次/分钟/client） |
| 500 | `internal_error` | 未预期异常（响应体不带堆栈） |

## 5. 实施顺序与状态

1. ✅ `api_token` 表（0005）+ `manage.py apitoken`（create/list/revoke）+ 鉴权装饰器
2. ✅ `/docs` 列表与详情（复用 `doclist` 查询与 `htmlsan`）
3. ✅ `/docs/{id}/content`（三种格式 + 同期声标记）
4. ✅ `/rundowns/{id}`（`/docforms/{doc_id}` 已随旧网页版式于 2026-11-09 移除）
5. ✅ 审计日志、契约测试（token/越权/增量/删除同步）；⏳ 限额未启用
6. ✅ v1.1 字幕语义：`kind=scene`、`role`、`marker`、`paragraphs_url`、正文 `etag`
7. ✅ v1.2 标题过滤与可插拔规则：`config/semantic_rules.toml`、非标准同期声/现场声、模板标题令牌联动
8. ✅ 公共说明页 `/api/` 与 OpenAPI `/api/openapi.json`
9. ✅ v1.3 Token 策略：scope 目录、`data_scope` 行级过滤、管理页编辑/轮换、
   `api_token_audit`、`docs.deleted.read`；越权资源统一 404
10. ✅ v1.4 查找与字典：`GET /rundowns`（列表）、`GET /rundown-cols`、`GET /tags`；
    复用现有 scope 与 `data_scope`，不新增迁移
11. ✅ v1.5 审核增量字段：`review_stage` / `review_stage_order` / `review_round` /
    `review_outdated` 进入列表、详情与正文元数据（`status` 枚举不变，`updated_at` 仍取 `modtime`）

测试：`pytest -m integration tests/test_api_integration.py`，纯逻辑在
`tests/test_api_unit.py`。上线前需在目标库执行 `manage.py migrate` 建出
`api_token`，再签发 token。

非目标（v1）：写入、附件、WebSocket、GraphQL。

## 6. 已拍板（2026-11-06）

1. **同期声口径**：段首 `【同期声】` + 常见变体（`（同期声）`、`同期声：` 等），返回段落 `index`；
   段中出现不标。
2. **可见范围**：token 不绑定个人，但每个 token 有独立 `data_scope`；可按记者、
   标签、类型、状态、存储池、串联单栏目限制。旧 token 迁移为全量，新 token 在
   管理页明确选择范围。
3. **删除同步**：需要；`include_deleted=1` 返回回收站稿件及 `deleted_at`。
