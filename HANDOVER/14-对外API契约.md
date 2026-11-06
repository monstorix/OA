# 14 · 对外 API 契约（草案 v0）

- 状态：**草案**，用于与调用方（字幕/剪辑/统计等）对齐字段；实现前需拍板文末 3 个问题
- 范围：v1 **只读**；不提供写入、上传、删除
- 依赖：PostgreSQL 18 + Django 原生栈已就绪；鉴权不复用网页 Cookie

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
| 存储 | 新表 `api_token`（迁移 0005）：`id / name / token_hash / scopes / created_at / last_used_at / expires_at / revoked` |
| 发放 | CLI `manage.py apitoken create --name 字幕组 --scopes docs.read,docs.text`，**明文只显示一次** |
| 校验 | 只存 SHA-256 哈希；支持吊销与到期；`last_used_at` 异步更新 |
| 传输 | 仅 HTTPS；不接受 query 传 token |
| 审计 | 每次请求记录 `client / path / status / ms`，失败与 404 也记 |

`scopes` 建议：`docs.read`（列表/元数据）、`docs.text`（正文）、`rundowns.read`、`docforms.read`。

> 说明：网页端权限用 `rbac` 位掩码，与 API token 的 scope 是两套体系，不要混用；API 默认按
> 「已发布/未删除」口径过滤，不继承个人可见范围。

## 3. 端点

### 3.1 `GET /api/v1/docs`

| 参数 | 说明 |
| --- | --- |
| `page` / `page_size` | 默认 1 / 20，`page_size` ≤ 100 |
| `gjdata_from` / `gjdata_to` | 播出日期闭区间，`YYYY-MM-DD` |
| `status` / `type` / `reporter` / `tag` | 与站内筛选同义 |
| `updated_since` | `doc.modtime >=` 该时间（增量同步） |
| `include_deleted` | `1` 时包含回收站（同步删除用；返回 `deleted_at`） |
| `order` | 固定 `id asc`（增量稳定）；`updated_since` 时改用 `modtime,id` |

`data`：

```json
{
  "items": [{
    "id": 10231,
    "title": "……",
    "gjdata": "2026-11-06",
    "status": 1,
    "type": 0,
    "reporter": {"id": 12, "name": "张三"},
    "tags": [{"id": 7, "name": "专栏A", "kind": 3}],
    "ver": 3,
    "updated_at": "2026-11-06 09:12:00",
    "deleted_at": null,
    "content_url": "/api/v1/docs/10231/content"
  }],
  "page": 1, "page_size": 20, "total": 128, "pages": 7
}
```

### 3.2 `GET /api/v1/docs/{id}`

元数据同 `items[]` 单条；额外返回 `etag`（`ver` + `modtime` 摘要），供客户端做条件请求。

### 3.3 `GET /api/v1/docs/{id}/content`

| 参数 | 说明 |
| --- | --- |
| `format` | `html`（默认，已清洗）/ `plain`（保留换行与空格）/ `paragraphs` |
| `sync` | `1` 时把同期声段落标为 `kind=sync`（默认开启） |

`paragraphs` 返回按块级标签切分的段落，不把整篇压成一行：

```json
{
  "id": 10231, "ver": 3, "format": "paragraphs",
  "paragraphs": [
    {"index": 1, "text": "主持人：今天上午……", "kind": "normal"},
    {"index": 2, "text": "【同期声】现场施工画面……", "kind": "sync"}
  ]
}
```

> 注意：`DocPlain` 生成列会去掉全部空白，**不能**直接作为字幕文本；`plain` / `paragraphs`
> 必须在请求时按块级标签剥离并保留空白。

### 3.4 `GET /api/v1/rundowns/{id}`

返回串联单头 + 条目（字段与站内一致）：

```json
{
  "id": 88, "rdate": "2026-11-06", "title": "晚间新闻", "status": 1,
  "items": [{
    "sortno": 1, "item_type": 0, "doc_id": 10231,
    "colname": "本台消息", "title": "……", "reporter": "张三",
    "duration": "02:30", "source": ""
  }]
}
```

### 3.5 `GET /api/v1/docforms/{doc_id}`

返回审播单模板算好的键值（与打印页同源），字段随模板 `rowdef`；v1 只读、单篇。

## 4. 错误码

| HTTP | code | 场景 |
| --- | --- | --- |
| 400 | `invalid_param` | 参数类型/范围错误 |
| 401 | `unauthorized` | 缺 token / 过期 / 吊销 |
| 403 | `forbidden` | scope 不足 |
| 404 | `not_found` | 不存在、已删除（未带 `include_deleted`）或不可见 |
| 429 | `rate_limited` | 超过配额（v1 预留，默认 60 次/分钟/client） |
| 500 | `internal_error` | 未预期异常（响应体不带堆栈） |

## 5. 实施顺序（供排期）

1. `api_token` 表 + `manage.py apitoken`（create/list/revoke）+ 鉴权中间件
2. `/docs` 列表与详情（复用 `doclist` 查询与 `htmlsan`）
3. `/docs/{id}/content`（三种格式 + 同期声标记）
4. `/rundowns/{id}`、`/docforms/{doc_id}`
5. 审计日志、限额、契约测试（token/越权/增量/删除同步）

非目标（v1）：写入、附件、WebSocket、GraphQL。

## 6. 待拍板

1. **同期声口径**：仅段首 `【同期声】` 算，还是 `（同期声）`、`同期声：` 等变体都算？是否需要返回段落序号/时间轴？
2. **可见范围**：token 是否按"全站已发布"放行（推荐），还是需要按记者/栏目白名单限制？
3. **删除同步**：外部方是否需要感知回收站（`include_deleted`），还是只给未删除数据即可？
