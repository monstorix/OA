"""PostgreSQL 检索表达式索引（pg_trgm）。

实测（本地 2 万行、每篇约 360 字，见交接记录）：

| 写法 | 稀有词（0 命中） | 全命中词 |
| --- | --- | --- |
| 裸 `LIKE`（列 collation = oa_ci，非确定性） | 32 s | 2.3 s |
| `LOWER(col COLLATE "C") LIKE …` | 30 ms | 16 ms |
| 上面的表达式 + trgm GIN 索引 | 毫秒级 | 走顺序扫描 |

索引表达式必须与 `core.search_index.kw_annotations()` 生成的 SQL **逐字一致**：
`LOWER("DocPlain" COLLATE "C")` / `LOWER("DocTitlePlain" COLLATE "C")`。

`pg_trgm` 视为运维前置项，本迁移尽力而为：
- 扩展装不上、或当前角色看不到 `gin_trgm_ops`（所在 schema 无 USAGE）→ 打印提示后
  跳过，检索仍走 C collation（30ms 级），**不会让 migrate 失败**；
- 使用 `atomic = False`：`CREATE EXTENSION`/`CREATE INDEX` 失败不会污染事务；
- 生产是否真正用上索引，用 `EXPLAIN ANALYZE` 核验（见推送后的预测试清单）。
"""

from django.db import migrations

# (索引名, 表名, 列名)
INDEXES = (
    ("idx_doc_plain_trgm", "doc", "DocPlain"),
    ("idx_doc_title_trgm", "doc", "DocTitlePlain"),
)
# 0001 / `dbport restore` 建的旧索引：直接对列建 gin_trgm_ops。列 collation 改成
# oa_ci（非确定性）后它们不再能服务 LIKE；换成上面的表达式索引，旧的一并清掉。
LEGACY_INDEXES = ("idx_doc_trgm_DocPlain", "idx_doc_trgm_DocTitlePlain")


def _opclass(cursor) -> str:
    cursor.execute(
        "SELECT n.nspname, o.opcname FROM pg_opclass o "
        "JOIN pg_namespace n ON n.oid = o.opcnamespace "
        "WHERE o.opcname = 'gin_trgm_ops' "
        "AND o.opcmethod = (SELECT oid FROM pg_am WHERE amname = 'gin') "
        "AND has_schema_privilege(n.oid, 'USAGE') "
        "ORDER BY n.nspname <> 'pg_catalog' "
        "LIMIT 1"
    )
    row = cursor.fetchone()
    if not row:
        return ""
    return '"%s"."%s"' % (str(row[0]).replace('"', '""'), str(row[1]).replace('"', '""'))


def create_indexes(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    connection = schema_editor.connection
    with connection.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
        if not cur.fetchone():
            try:
                cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
            except Exception as exc:  # noqa: BLE001 —— 尽力而为，不阻断 migrate
                print("  ! 跳过检索表达式索引：pg_trgm 不可用（%s）" % str(exc)[:80])
                return
    with connection.cursor() as cur:
        opclass = _opclass(cur)
    if not opclass:
        print("  ! 跳过检索表达式索引：当前角色看不到 gin_trgm_ops"
              "（检查 pg_trgm 所在 schema 的 USAGE 权限）")
        return
    for name, table, column in INDEXES:
        sql = ('CREATE INDEX IF NOT EXISTS "%s" ON "%s" USING gin '
               '((LOWER("%s" COLLATE "C")) %s)' % (name, table, column, opclass))
        try:
            schema_editor.execute(sql)
        except Exception as exc:  # noqa: BLE001
            print("  ! 索引 %s 创建失败（%s）；检索仍可用，只是不走索引"
                  % (name, str(exc)[:80]))
    # 新索引建好后清掉旧的：旧索引直接建在列上，列 collation 变成 oa_ci（非确定性）
    # 之后无法再服务 LIKE，留着只增加写放大。
    with connection.cursor() as cur:
        cur.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
            "AND indexname = ANY(%s)", [list(LEGACY_INDEXES)]
        )
        legacy = [row[0] for row in cur.fetchall()]
    for name in legacy:
        try:
            schema_editor.execute('DROP INDEX IF EXISTS "%s"' % name)
        except Exception as exc:  # noqa: BLE001
            print("  ! 旧索引 %s 删除失败（%s）；不影响检索" % (name, str(exc)[:80]))


def drop_indexes(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for name, _table, _column in INDEXES:
        try:
            schema_editor.execute('DROP INDEX IF EXISTS "%s"' % name)
        except Exception:  # noqa: BLE001 —— 回滚时索引不存在/不可删都不该阻断
            pass


class Migration(migrations.Migration):

    # CREATE EXTENSION 失败会中止所在事务；非原子迁移让单条失败不影响后续/回滚。
    atomic = False

    dependencies = [
        ("core", "0002_pg_collation"),
    ]

    operations = [
        migrations.RunPython(create_indexes, drop_indexes),
    ]
