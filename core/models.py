"""旧库表的只读映射（managed=False）。

第二阶段不改表结构：所有模型均 managed=False，Django 不建表、不改表，
旧站 ASP 逻辑完全不受影响。字段名刻意沿用旧库原始大小写，便于与
VBScript 侧逐字段对照（不按 PEP8 重命名）。

注意：
- 生成列 DocPlain / DocTitlePlain 由数据库自行维护，代码只读不写。
- 无独立主键的关联表（doc_tags / doc_reporters / doc_edit_locks /
  doc_old_map）在旧库中是复合键；此处取首列作 Django 主键以满足 ORM
  约束，仅用于读取，不要通过 save()/delete() 写回。
"""

from django.db import models


class Doc(models.Model):
    """稿件主表。"""

    id = models.AutoField(primary_key=True)
    DocTitle = models.TextField(null=True, blank=True)
    DocData = models.DateTimeField(null=True, blank=True)   # 旧库字段名易误解，实为时间
    DocContent = models.TextField(null=True, blank=True)
    gjdata = models.DateTimeField(null=True, blank=True)
    Reporter = models.IntegerField(null=True, blank=True)
    modder = models.IntegerField(null=True, blank=True)
    modtime = models.DateTimeField(null=True, blank=True)
    status = models.BigIntegerField(null=True, blank=True)
    type = models.BigIntegerField(null=True, blank=True)
    DocPlain = models.TextField(null=True, blank=True)       # STORED 生成列（只读）
    ver = models.IntegerField(null=True, blank=True)
    # 回收站与存储池（结构由 manage.py docstorage 管理）
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.IntegerField(null=True, blank=True)
    pool = models.IntegerField(default=0)
    # 入库时间：`pool=1` 时有效，用于「谁最近进的冷备」「入冷备多久了」
    pool_at = models.DateTimeField(null=True, blank=True)
    DocTitlePlain = models.TextField(null=True, blank=True)  # STORED 生成列（只读）

    class Meta:
        managed = False
        db_table = "doc"
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.id}: {self.DocTitle or ''}"


class OAUser(models.Model):
    """用户表。身份组/权限不在旧库：见 `core.rbac`（存于 site_settings）。

    旧库的 `urole`（中文角色名）与 `sflk` 已不再映射——v2 不读写这两列，
    旧站下线后可以用 `manage.py legacy drop` 直接删列，不影响新栈。
    """

    id = models.AutoField(primary_key=True)
    username = models.CharField(max_length=20, null=True, blank=True)
    password = models.CharField(max_length=225, null=True, blank=True)
    sec_q = models.CharField(max_length=100, null=True, blank=True)
    sec_a = models.CharField(max_length=225, null=True, blank=True)

    # ---- 权限判定的对象方法（对齐 Django 的 user.has_perm(perm, obj) 形态）----
    # 真实判定仍在 core.rbac（身份组 + 位掩码），这里只是让它长得像 Django，
    # 视图与模板不必再 import rbac 才能提问。
    def has_perm(self, perm: str, obj=None) -> bool:
        from core import rbac

        return rbac.has_perm(self, perm, obj)

    def has_perms(self, perms, obj=None) -> bool:
        return all(self.has_perm(p, obj) for p in perms)

    class Meta:
        managed = False
        db_table = "oauser"
        ordering = ["id"]

    def __str__(self) -> str:
        return self.username or f"#{self.id}"

    # —— Django 模板与装饰器所需的最小用户协议 ——
    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    @property
    def role(self) -> str:
        """身份组 key（admin/editor/reporter 或自定义组）。"""
        from core import rbac

        return rbac.group_key_for(self)

    @property
    def role_label(self) -> str:
        from core import rbac

        return rbac.label_for(self)


class Tag(models.Model):
    """标签：kind 1=平台 2=类型 3=专栏。"""

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=50, null=True, blank=True)
    color = models.CharField(max_length=7, null=True, blank=True)
    kind = models.SmallIntegerField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "tags"
        ordering = ["kind", "id"]

    def __str__(self) -> str:
        return self.name or f"#{self.id}"


class DocTag(models.Model):
    """稿件-标签关联（复合键表，取 doc_id 作 ORM 主键，只读）。"""

    doc_id = models.IntegerField(primary_key=True)
    tags_id = models.IntegerField()

    class Meta:
        managed = False
        db_table = "doc_tags"


class Rundown(models.Model):
    """播出串联单。"""

    id = models.AutoField(primary_key=True)
    rdate = models.DateField(null=True, blank=True)
    title = models.CharField(max_length=100, null=True, blank=True)
    tpl_id = models.IntegerField(null=True, blank=True)
    status = models.SmallIntegerField(null=True, blank=True)
    creator_id = models.IntegerField(null=True, blank=True)
    creator_name = models.CharField(max_length=20, null=True, blank=True)
    create_time = models.DateTimeField(null=True, blank=True)
    mod_time = models.DateTimeField(null=True, blank=True)
    remark = models.CharField(max_length=255, null=True, blank=True)
    colname = models.CharField(max_length=50, null=True, blank=True)

    class Meta:
        managed = False
        db_table = "rundown"
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.rdate or ''} {self.title or ''}".strip() or f"#{self.id}"


class RundownItem(models.Model):
    """串联单条目（item_type 0=系统稿件 / 1=自拟）。"""

    id = models.AutoField(primary_key=True)
    rundown_id = models.IntegerField(null=True, blank=True)
    sortno = models.IntegerField(null=True, blank=True)
    item_type = models.SmallIntegerField(null=True, blank=True)
    doc_id = models.IntegerField(null=True, blank=True)
    colname = models.CharField(max_length=50, null=True, blank=True)
    title = models.CharField(max_length=200, null=True, blank=True)
    reporter = models.CharField(max_length=100, null=True, blank=True)
    duration = models.CharField(max_length=20, null=True, blank=True)
    source = models.CharField(max_length=100, null=True, blank=True)
    remark = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        managed = False
        db_table = "rundown_item"
        ordering = ["sortno", "id"]


class RundownTpl(models.Model):
    """串联单打印模板（硬布局参数）。"""

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=50, null=True, blank=True)
    scope = models.SmallIntegerField(null=True, blank=True)
    cols = models.CharField(max_length=255, null=True, blank=True)
    headtext = models.CharField(max_length=100, null=True, blank=True)
    signline = models.CharField(max_length=255, null=True, blank=True)
    signstyle = models.SmallIntegerField(null=True, blank=True)
    paper = models.SmallIntegerField(null=True, blank=True)
    defcol = models.CharField(max_length=50, null=True, blank=True)
    titleprefix = models.CharField(max_length=60, null=True, blank=True)
    headprefix = models.SmallIntegerField(null=True, blank=True)
    txthead = models.CharField(max_length=200, null=True, blank=True)
    txtitem = models.CharField(max_length=120, null=True, blank=True)
    remark = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        managed = False
        db_table = "rundown_tpl"
        ordering = ["id"]


class RundownCol(models.Model):
    """栏目字典。"""

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=50, null=True, blank=True)
    sortno = models.IntegerField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "rundown_col"
        ordering = ["sortno", "id"]


class DocformTpl(models.Model):
    """审播单模板。"""

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=50, null=True, blank=True)
    headtext = models.CharField(max_length=100, null=True, blank=True)
    rowdef = models.TextField(null=True, blank=True)
    paper = models.SmallIntegerField(null=True, blank=True)
    headprefix = models.SmallIntegerField(null=True, blank=True)
    remark = models.CharField(max_length=255, null=True, blank=True)
    titleprefix = models.CharField(max_length=60, null=True, blank=True)

    class Meta:
        managed = False
        db_table = "docform_tpl"
        ordering = ["id"]


class DocRevision(models.Model):
    """稿件修改记录（版本历史与差异）。"""

    id = models.AutoField(primary_key=True)
    doc_id = models.IntegerField(null=True, blank=True)
    ver = models.IntegerField(null=True, blank=True)
    editor_id = models.IntegerField(null=True, blank=True)
    editor_name = models.CharField(max_length=20, null=True, blank=True)
    edit_time = models.DateTimeField(null=True, blank=True)
    diff_html = models.TextField(null=True, blank=True)
    content = models.TextField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "doc_revisions"
        ordering = ["doc_id", "-ver"]


class SiteSetting(models.Model):
    """键值型站点设置（平台名/配色/评分上限等）。"""

    setting_key = models.CharField(max_length=50, primary_key=True)
    setting_value = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        managed = False
        db_table = "site_settings"


class DocReporter(models.Model):
    """稿件-记者分配与评分（复合键表，只读）。"""

    doc_id = models.IntegerField(primary_key=True)
    user_id = models.IntegerField()
    score = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)

    class Meta:
        managed = False
        db_table = "doc_reporters"


class DocEditLock(models.Model):
    """编辑锁（心跳续约，复合键表，只读）。"""

    doc_id = models.IntegerField(primary_key=True)
    user_id = models.IntegerField(null=True, blank=True)
    user_name = models.CharField(max_length=20, null=True, blank=True)
    hb_time = models.DateTimeField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "doc_edit_locks"


class DocOldMap(models.Model):
    """旧系统记录号 → 新库稿件 映射（迁移对账用，复合键表，只读）。"""

    old_id = models.IntegerField(primary_key=True)
    doc_id = models.IntegerField(null=True, blank=True)
    old_reporter = models.IntegerField(null=True, blank=True)
    migrated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "doc_old_map"


class DocPoolLog(models.Model):
    """存储池操作台账：每次批量归档/还原/开关变更一笔（只写不改）。

    为什么要有这张表：`doc.pool` 只是**当前状态**，看不到「谁在什么时候把哪些人
    的稿件放进去了」。管理员追溯设置、或想单独捞回某位记者的稿件时无从下手。
    台账记录**条件**而不是「受影响的稿件 id 列表」——批次可能上千篇，逐条存 id
    既臃肿又难读；条件（记者 / 日期范围）+ 篇数足以复现与审计，配合稿件的
    `Reporter`/`gjdata` 不会变，回放是可靠的。

    `user_name` 存快照：账号改名或停用后，历史记录仍应读得懂。
    """

    id = models.BigAutoField(primary_key=True)
    created_at = models.DateTimeField()
    user_id = models.IntegerField()
    user_name = models.CharField(max_length=64, default="")
    action = models.CharField(max_length=16)      # archive / restore / include
    mode = models.CharField(max_length=16, default="")   # reporter / date / site
    cond_text = models.CharField(max_length=255, default="")
    doc_count = models.IntegerField(default=0)
    reporter_ids = models.CharField(max_length=255, default="")  # 逗号分隔，便于回溯
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "doc_pool_log"
        ordering = ["-id"]
