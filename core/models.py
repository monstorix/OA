"""业务模型（Django 原生结构）。

结构由 `core/migrations` 管理；历史快照库通过真实校准迁移逐步收敛，
并用 `manage.py schema_audit` 做模型声明与物理库对账。

结构表达说明：
- `plain` / `title_plain` 是 `GeneratedField(db_persist=True)`（物理列沿用
  `DocPlain` / `DocTitlePlain`），表达式由 `core/migrations/_schema_postgres.py`
  按 PG 方言定义（列 collation 为 `oa_ci`，检索层再显式 `COLLATE "C"`，见
  `core/search_index.py`）；
- `doc_tags` / `doc_reporters` / `doc_edit_locks` 使用 Django 5.2 的
  `CompositePrimaryKey` + 真外键；
- 用户与权限已迁入 Django 自定义用户模型 `OAUser`（`users` 表）与
  `auth_group` / `auth_permission`；
- 关联表（修订、清洗台账、池台账、串联单条目、API 令牌/审计）已改为真实
  ForeignKey；`Doc` 主表展示字段已收敛为 Django 风格命名（物理列名保持兼容）。
"""

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.db.models import F, Func, Q
from django.utils import timezone
from django.utils.crypto import salted_hmac

from core.fields import NaiveDateTimeField


def _strip_spaces(expr):
    """MariaDB 3 参数 regexp_replace（默认全替换）：去掉 HTML 标签后的空白。

    外层再套一层 `Func(template='%(expressions)s')` 是 Django `GeneratedField`
    的常见写法：内层负责生成函数调用，外层只把结果原样嵌入 DDL。
    """

    return Func(
        Func(
            expr,
            function="REGEXP_REPLACE",
            template="regexp_replace(COALESCE(%(expressions)s,''), "
                     "'[[:space:]　]+', '')",
        ),
        function="REGEXP_REPLACE",
        template="%(expressions)s",
    )


DOC_PLAIN = Func(
    Func(
        F("content"),
        function="REGEXP_REPLACE",
        template="regexp_replace(COALESCE(%(expressions)s,''), '<[^>]+>', ' ')",
    ),
    function="REGEXP_REPLACE",
    template="regexp_replace(%(expressions)s, '[[:space:]　]+', '')",
)

DOC_TITLE_PLAIN = _strip_spaces(F("title"))


class Doc(models.Model):
    """稿件主表。"""

    id = models.AutoField(primary_key=True)
    title = models.TextField(null=True, blank=True, db_column="DocTitle")
    # 提交时间（物理列沿用历史名 DocData）
    submitted_at = NaiveDateTimeField(null=True, blank=True, db_column="DocData")
    content = models.TextField(null=True, blank=True, db_column="DocContent")
    # 播出日期（物理列沿用历史名 gjdata）
    play_at = NaiveDateTimeField(null=True, blank=True, db_column="gjdata")
    reporter = models.ForeignKey(
        "OAUser", null=True, blank=True, on_delete=models.SET_NULL, related_name="reported_docs"
    )
    modifier = models.ForeignKey(
        "OAUser", null=True, blank=True, on_delete=models.SET_NULL, related_name="modified_docs"
    )
    modtime = NaiveDateTimeField(null=True, blank=True)
    status = models.BigIntegerField(null=True, blank=True)
    # 平台外键：直接指向 Platform.code；新稿件默认归入标准平台
    platform = models.ForeignKey(
        "Platform", on_delete=models.PROTECT, related_name="docs",
        default="standard", db_default="standard",
    )
    # STORED 生成列：数据库自维护，ORM 只读
    plain = models.GeneratedField(
        expression=DOC_PLAIN, output_field=models.TextField(),
        db_persist=True, db_column="DocPlain",
    )
    ver = models.IntegerField(default=1, db_default=1)
    # 行版本：任何一次持久化（正文或元数据）都 +1，用于协作冲突检测；
    # ver 仍只随正文变化，保证「一个版号一条修订记录」。
    row_ver = models.IntegerField(default=1, db_default=1)
    title_plain = models.GeneratedField(
        expression=DOC_TITLE_PLAIN, output_field=models.TextField(),
        db_persist=True, db_column="DocTitlePlain",
    )
    # 回收站与存储池
    deleted_at = NaiveDateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        "OAUser", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    pool = models.SmallIntegerField(default=0, db_default=0)
    pool_at = NaiveDateTimeField(null=True, blank=True)
    # 审核流程：在途稿件固定使用 review_flow（为空时按平台/默认流程解析）；
    # review_stage 为当前待审阶段序号（0 表示无待审阶段），review_round 为轮次，
    # review_approved_ver 为最近一次终审通过时的正文版号（用于识别审后改稿）。
    review_flow = models.ForeignKey(
        "ReviewFlow", null=True, blank=True, on_delete=models.PROTECT,
        related_name="docs",
    )
    review_stage = models.PositiveSmallIntegerField(default=0, db_default=0)
    review_round = models.IntegerField(default=1, db_default=1)
    review_approved_ver = models.IntegerField(default=0, db_default=0)

    class Meta:
        managed = True
        db_table = "doc"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["platform", "submitted_at"], name="idx_doc_platform_data"),
            models.Index(fields=["submitted_at"], name="idx_doc_data"),
            models.Index(fields=["reporter"], name="idx_doc_reporter"),
            models.Index(fields=["play_at"], name="idx_doc_gjdata"),
            models.Index(fields=["deleted_at"], name="idx_doc_deleted"),
            models.Index(fields=["status"], name="idx_doc_status"),
            models.Index(fields=["pool", "id"], name="idx_doc_pool_id"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(ver__gte=1), name="ck_doc_ver"),
            models.CheckConstraint(condition=Q(pool__in=(0, 1)), name="ck_doc_pool"),
        ]

    def save(self, *args, **kwargs):
        """不带 id 的 ORM 插入也走统一取号。

        业务写路径（`docs_edit` / `legacy_migrate`）本来就会显式 `id=next_doc_id()`；
        但测试、脚本仍可能 `Doc.objects.create(...)` 让数据库 identity 分配。
        PG 的 identity 不会因显式 id 前进，因此这里补一层：插入且未指定 id 时
        先用 `next_doc_id()` 取号，既修复历史序列落后，也避免再次撞主键。
        """
        if self._state.adding and self.id is None:
            from core.doclist import next_doc_id

            self.id = next_doc_id()
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.id}: {self.title or ''}"


class OAUserManager(BaseUserManager):
    """Django 自定义用户管理器。"""

    use_in_migrations = True

    def _create_user(self, username, password, **extra_fields):
        username = (username or "").strip()
        if not username:
            raise ValueError("用户名不能为空")
        user = self.model(username=username, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, username, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(username, password, **extra_fields)

    def create_superuser(self, username, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        return self._create_user(username, password, **extra_fields)


class OAUser(AbstractBaseUser, PermissionsMixin):
    """原生 Django 自定义用户模型。

    身份组与权限走 Django `auth.Group` / `auth.Permission` 表；`core.rbac`
    作为兼容适配层保留旧权限键调用方式。密保字段与 `session_version` 是
    业务扩展字段，保留以兼容注册/找回密码与多端强制下线。
    """

    id = models.AutoField(primary_key=True)
    username = models.CharField(max_length=20, unique=True, db_collation="oa_ci")
    security_question = models.CharField(max_length=100, null=True, blank=True)
    security_answer = models.CharField(max_length=225, null=True, blank=True)
    # 会话代际：改密/管理员强制下线时 +1，旧会话的 auth hash 立即失效。
    session_version = models.IntegerField(default=0, db_default=0)
    is_staff = models.BooleanField(default=False, db_default=False)
    is_active = models.BooleanField(default=True, db_default=True)
    email = models.EmailField(blank=True, default="")
    date_joined = NaiveDateTimeField(default=timezone.now)
    last_login = NaiveDateTimeField(null=True, blank=True)

    objects = OAUserManager()

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = []

    class Meta:
        managed = True
        db_table = "users"
        ordering = ["id"]

    def __str__(self) -> str:
        return self.username or f"#{self.id}"

    def get_session_auth_hash(self) -> str:
        """口令或 session_version 变化即让旧会话失效（兼容既有签名 Cookie）。"""
        key_salt = "django.contrib.auth.models.AbstractBaseUser.get_session_auth_hash"
        value = "%s:%s" % (self.password or "", self.session_version or 0)
        return salted_hmac(key_salt, value, algorithm="sha256").hexdigest()

    def has_perm(self, perm: str, obj=None) -> bool:
        from core import rbac

        if perm.startswith("core."):
            perm = perm[len("core."):]
        return rbac.has_perm(self, perm, obj)

    def has_perms(self, perms, obj=None) -> bool:
        return all(self.has_perm(p, obj) for p in perms)

    @property
    def group_labels(self) -> tuple[str, ...]:
        from core import rbac

        return rbac.group_labels_for(self)

    @property
    def group_label(self) -> str:
        from core import rbac

        return rbac.label_for(self)


class RoleProfile(models.Model):
    """Django auth Group 的业务显示名补充（Group 表本身只有 name 字段）。"""

    group = models.OneToOneField(
        "auth.Group", on_delete=models.CASCADE, related_name="role_profile"
    )
    label = models.CharField(max_length=60)

    class Meta:
        managed = True
        db_table = "role_profiles"


class LoginAttempt(models.Model):
    """登录失败计数：按「用户名 + 客户端 IP」落库，替代可被清 Cookie 绕过的会话计数。"""

    key = models.CharField(max_length=64, primary_key=True)
    fails = models.IntegerField(default=0, db_default=0)
    locked_until = NaiveDateTimeField(null=True, blank=True)
    updated_at = NaiveDateTimeField(auto_now=True)

    class Meta:
        managed = True
        db_table = "login_attempts"


class Tag(models.Model):
    """标签：kind 1=平台 2=类型 3=专栏（短期集中报道） 4=栏目（长期节目栏目）。"""

    KIND_PLATFORM = 1
    KIND_TYPE = 2
    KIND_SPECIAL = 3
    KIND_COLUMN = 4

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=50)
    color = models.CharField(max_length=7, default="#E5ECF9")
    kind = models.SmallIntegerField(default=3)

    class Meta:
        managed = True
        db_table = "tags"
        ordering = ["kind", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["name", "kind"], name="uniq_tag_name_kind"
            ),
        ]

    def __str__(self) -> str:
        return self.name or f"#{self.id}"


class DocTag(models.Model):
    """稿件-标签关联（复合主键 + 真外键）。"""

    pk = models.CompositePrimaryKey("doc", "tag")
    doc = models.ForeignKey(
        Doc, db_column="doc_id", on_delete=models.CASCADE, related_name="+"
    )
    tag = models.ForeignKey(
        Tag, on_delete=models.CASCADE, related_name="+"
    )

    class Meta:
        managed = True
        db_table = "doc_tags"
        indexes = [
            # 与旧库的 FK_doc_tags_tags 对齐：按标签反查稿件
            models.Index(fields=["tag"], name="FK_doc_tags_tags"),
        ]


class ReviewFlow(models.Model):
    """审核流程：若干有序阶段组成的一套审稿路径。

    未指定流程的稿件落到默认流程（is_default），平台可通过
    ``Platform.review_flow`` 绑定差异化流程；没有任何可用配置时服务层会
    合成单阶段默认流程兜底，保证单审场景始终可用。
    """

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=50, unique=True)
    is_default = models.BooleanField(default=False, db_default=False)
    enabled = models.BooleanField(default=True, db_default=True)

    class Meta:
        managed = True
        db_table = "review_flows"
        ordering = ["-is_default", "id"]

    def __str__(self) -> str:
        return self.name or f"#{self.id}"


class ReviewStage(models.Model):
    """审核流程中的单个阶段；``groups`` 为空表示不限身份组（需具备 docs.review）。"""

    id = models.AutoField(primary_key=True)
    flow = models.ForeignKey(
        ReviewFlow, on_delete=models.CASCADE, related_name="stages"
    )
    key = models.CharField(max_length=40)
    name = models.CharField(max_length=40)
    sortno = models.PositiveSmallIntegerField(default=1)
    enabled = models.BooleanField(default=True, db_default=True)
    groups = models.ManyToManyField(
        "auth.Group", blank=True, related_name="review_stages"
    )

    class Meta:
        managed = True
        db_table = "review_stages"
        ordering = ["flow_id", "sortno", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["flow", "key"], name="uniq_review_stage_key",
            ),
            models.UniqueConstraint(
                fields=["flow", "sortno"], name="uniq_review_stage_sortno",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name}（{self.key}）"


class Platform(models.Model):
    """稿件平台标签：稳定字符串编码为主键，稿件通过 ``Doc.platform`` 外键关联。"""

    code = models.CharField(max_length=32, primary_key=True)
    name = models.CharField(max_length=20)
    color = models.CharField(max_length=7, default="#E5ECF9")
    icon = models.CharField(max_length=40, default="bi-tv")
    sortno = models.IntegerField(default=0)
    enabled = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    # {doctype} 输出标签（如「标准稿件」「新媒体稿件」），与显示名独立配置。
    doctype_label = models.CharField(max_length=30, blank=True, default="")
    scorable = models.BooleanField(default=False)
    # 平台可绑定差异化审核流程；为空走默认流程。
    review_flow = models.ForeignKey(
        ReviewFlow, null=True, blank=True, on_delete=models.PROTECT,
        related_name="platforms",
    )

    class Meta:
        managed = True
        db_table = "platforms"
        ordering = ["sortno", "code"]

    def __str__(self) -> str:
        return self.name or self.code


class TagRule(models.Model):
    """稿件归类规则：平台与类型/专栏标签的确定性匹配配置。

    平台目标使用 ``Platform`` 字符串编码外键；没有平台规则命中时按默认平台处理。
    """

    TARGET_PLATFORM = "platform"
    TARGET_TAG = "tag"
    TARGET_CHOICES = (
        (TARGET_PLATFORM, "平台"),
        (TARGET_TAG, "标签"),
    )
    SCOPE_CHOICES = (
        ("both", "标题和正文"),
        ("title", "仅标题"),
        ("content", "仅正文"),
    )
    MODE_CHOICES = (
        ("any", "任一条件满足"),
        ("all", "全部条件满足"),
    )

    id = models.AutoField(primary_key=True)
    target_kind = models.CharField(
        max_length=10, choices=TARGET_CHOICES, default=TARGET_TAG,
    )
    tag = models.ForeignKey(
        Tag, null=True, blank=True, on_delete=models.CASCADE,
        related_name="classify_rules",
    )
    platform = models.ForeignKey(
        Platform, null=True, blank=True, on_delete=models.CASCADE,
        db_column="platform_code", related_name="classify_rules",
    )
    # 同一条规则可同时指定平台、一个类型标签与若干专栏标签（并行目标）；
    # ``tag`` 保留作兼容列，新规则把全部标签目标写入 ``target_tags``。
    target_tags = models.ManyToManyField(
        Tag, blank=True, related_name="classify_rule_targets",
    )
    # 同一非空分组内的规则互斥：仅命中效果最优的一条生效；留空表示可并行。
    exclusive_group = models.CharField(max_length=40, blank=True, default="")
    enabled = models.BooleanField(default=True)
    priority = models.IntegerField(default=0)
    keywords = models.TextField(blank=True, default="")
    exclude_keywords = models.TextField(blank=True, default="")
    keyword_scope = models.CharField(
        max_length=10, choices=SCOPE_CHOICES, default="both",
    )
    keyword_mode = models.CharField(
        max_length=10, choices=MODE_CHOICES, default="any",
    )
    min_keyword_hits = models.PositiveSmallIntegerField(default=1)
    min_sync = models.PositiveSmallIntegerField(default=0)
    min_scene = models.PositiveSmallIntegerField(default=0)
    min_lead = models.PositiveSmallIntegerField(default=0)
    signal_mode = models.CharField(
        max_length=10, choices=MODE_CHOICES, default="all",
    )
    condition_mode = models.CharField(
        max_length=10, choices=MODE_CHOICES, default="all",
    )
    auto_fill = models.BooleanField(default=True)
    note = models.CharField(max_length=120, blank=True, default="")

    class Meta:
        managed = True
        db_table = "tag_rules"
        ordering = ["-priority", "id"]
        indexes = [
            models.Index(fields=["target_kind", "enabled"], name="idx_tag_rule_target"),
        ]

    def __str__(self) -> str:
        if self.target_kind == self.TARGET_PLATFORM:
            return "平台规则 %s" % (self.platform_id or "?")
        return "标签规则 #%s" % (self.tag_id or 0)


class Rundown(models.Model):
    """播出串联单（节目编排单）。"""

    STATUS_DRAFT = 0
    STATUS_EDITING = 1
    STATUS_FINALIZED = 2
    STATUS_BROADCAST = 3
    STATUS_ARCHIVED = 4

    id = models.AutoField(primary_key=True)
    rdate = models.DateField()
    title = models.CharField(max_length=100, default="")
    status = models.SmallIntegerField(default=STATUS_DRAFT)
    creator = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="creator_id", related_name="+",
    )
    creator_name = models.CharField(max_length=20, default="")
    owner = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="owner_id", related_name="+",
    )
    owner_name = models.CharField(max_length=20, default="")
    create_time = NaiveDateTimeField()
    mod_time = NaiveDateTimeField(null=True, blank=True)
    finalized_at = NaiveDateTimeField(null=True, blank=True)
    finalized_by_name = models.CharField(max_length=20, default="")
    # 定稿后默认锁定内容编辑；需有权限者解锁并留痕，解锁后可重新锁定
    locked = models.BooleanField(default=False, db_default=False)
    unlocked_at = NaiveDateTimeField(null=True, blank=True)
    unlocked_by_name = models.CharField(max_length=20, default="")
    remark = models.CharField(max_length=255, default="")
    colname = models.CharField(max_length=50, default="")
    # 默认栏目（整单级）：新条目/未指定栏目条目的初始值。已有条目的栏目在
    # RundownItemColumn 中显式保存，修改默认栏目不会回溯改已有条目。
    default_column = models.ForeignKey(
        "RundownCol", null=True, blank=True, on_delete=models.SET_NULL,
        db_column="default_column_id", related_name="+",
    )
    # 输出模板方案（FormType.code）；作为输出设置保留，编排主表单不再展示。
    template_code = models.CharField(max_length=20, blank=True, default="", db_index=True)
    # 乐观并发版本：整单/条目保存时比对，避免多人编排时后写静默覆盖先写。
    version = models.IntegerField(default=0, db_default=0)

    class Meta:
        managed = True
        db_table = "rundown"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["rdate"], name="idx_rundown_date"),
        ]

    def __str__(self) -> str:
        return f"{self.rdate or ''} {self.title or ''}".strip() or f"#{self.id}"


class RundownItem(models.Model):
    """串联单条目（item_type 0=系统稿件 / 1=自拟）。"""

    id = models.AutoField(primary_key=True)
    rundown = models.ForeignKey(
        Rundown, on_delete=models.CASCADE, db_column="rundown_id", related_name="+"
    )
    sortno = models.IntegerField(default=0)
    item_type = models.SmallIntegerField(default=1)
    doc = models.ForeignKey(
        Doc, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="doc_id", related_name="+",
    )
    colname = models.CharField(max_length=50, default="")
    # 重播/再次选用溯源：指向被复制的来源条目（仅追溯，不改变排期语义）。
    replay_of = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL,
        db_column="replay_of_id", related_name="replays",
    )
    title = models.CharField(max_length=200, default="")
    reporter = models.CharField(max_length=100, default="")
    duration = models.CharField(max_length=20, default="")
    planned_duration_seconds = models.IntegerField(null=True, blank=True)
    source = models.CharField(max_length=100, default="")
    remark = models.CharField(max_length=255, default="")
    # 入单/同步时记录的稿件快照，用于识别稿件改题、改署名、审稿状态变化
    doc_title_snapshot = models.CharField(max_length=200, default="")
    doc_reporter_snapshot = models.CharField(max_length=100, default="")
    doc_source_snapshot = models.CharField(max_length=100, default="")
    doc_ver_snapshot = models.IntegerField(null=True, blank=True)
    doc_status_snapshot = models.SmallIntegerField(null=True, blank=True)
    updated_at = NaiveDateTimeField(null=True, blank=True)

    class Meta:
        managed = True
        db_table = "rundown_item"
        ordering = ["sortno", "id"]
        indexes = [
            models.Index(fields=["rundown"], name="idx_ri_rundown"),
        ]


class RundownCol(models.Model):
    """栏目主数据；与 Tag(kind=4 栏目) 同源，template_code 指向默认输出方案。

    `enabled=False` 为停用：被历史节目单/稿件引用的栏目不再物理删除，只停用，
    避免留下孤立栏目名或打断历史版本/权限范围。
    """

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=50, unique=True)
    sortno = models.IntegerField(default=0)
    template_code = models.CharField(max_length=20, blank=True, default="")
    enabled = models.BooleanField(default=True, db_default=True)
    tag = models.OneToOneField(
        Tag, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="rundown_column",
    )

    class Meta:
        managed = True
        db_table = "rundown_col"
        ordering = ["sortno", "id"]


class RundownItemColumn(models.Model):
    """条目-栏目归属：一次播出（RundownItem）可归入多个栏目，其中一个为主栏目。

    主栏目用于分组、`{i_colname}` 与打印前缀；附加栏目用于筛选、使用统计与
    跨栏目归属。每个条目 0..N 条关联；有关联时必须有且仅有一个 is_primary。
    """

    id = models.AutoField(primary_key=True)
    item = models.ForeignKey(
        RundownItem, on_delete=models.CASCADE, db_column="item_id",
        related_name="column_links",
    )
    column = models.ForeignKey(
        RundownCol, on_delete=models.PROTECT, db_column="column_id",
        related_name="item_links",
    )
    is_primary = models.BooleanField(default=False, db_default=False)
    sortno = models.SmallIntegerField(default=0)

    class Meta:
        managed = True
        db_table = "rundown_item_columns"
        ordering = ["sortno", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["item", "column"], name="uniq_item_column"
            ),
            models.UniqueConstraint(
                fields=["item"],
                condition=models.Q(is_primary=True),
                name="uniq_item_primary_column",
            ),
        ]
        indexes = [
            models.Index(fields=["column"], name="idx_ric_column"),
        ]


class OutputBinding(models.Model):
    """输出绑定：把模板方案从业务字段中独立出来，支持单份/栏目/全局三层覆盖。

    迁移期旧 `Rundown.template_code` / `RundownCol.template_code` 继续作为兼容
    兜底读取；新写入通过 `core.output_bindings` 同时维护本表与旧字段。
    """

    SCOPE_COLUMN = 1
    SCOPE_RUNDOWN = 2
    SCOPE_GLOBAL = 3

    id = models.AutoField(primary_key=True)
    scope = models.SmallIntegerField(default=SCOPE_RUNDOWN)
    column = models.ForeignKey(
        RundownCol, null=True, blank=True, on_delete=models.CASCADE,
        db_column="column_id", related_name="+",
    )
    rundown = models.ForeignKey(
        Rundown, null=True, blank=True, on_delete=models.CASCADE,
        db_column="rundown_id", related_name="+",
    )
    profile_code = models.CharField(max_length=20, blank=True, default="")
    reserve_policy = models.CharField(max_length=10, blank=True, default="")
    note = models.CharField(max_length=255, default="")
    updated_at = NaiveDateTimeField(null=True, blank=True)
    updated_by_name = models.CharField(max_length=20, default="")

    class Meta:
        managed = True
        db_table = "output_bindings"
        ordering = ["scope", "id"]
        indexes = [
            models.Index(fields=["scope", "column"], name="idx_ob_scope_col"),
            models.Index(fields=["scope", "rundown"], name="idx_ob_scope_rd"),
        ]


class RundownSnapshot(models.Model):
    """串联单快照：定稿/归档/手动冻结投影后的输出内容，历史打印不受后续改稿影响。"""

    KIND_FINAL = "final"
    KIND_PRINT = "print"
    KIND_ARCHIVE = "archive"
    KIND_MANUAL = "manual"

    id = models.AutoField(primary_key=True)
    rundown = models.ForeignKey(
        Rundown, on_delete=models.CASCADE, db_column="rundown_id",
        related_name="snapshots",
    )
    version = models.IntegerField(default=0)
    kind = models.CharField(max_length=16, default=KIND_MANUAL)
    payload_json = models.TextField(default="")
    template_ref = models.CharField(max_length=255, blank=True, default="")
    created_by_name = models.CharField(max_length=20, default="")
    created_at = NaiveDateTimeField(null=True, blank=True)
    note = models.CharField(max_length=255, default="")

    class Meta:
        managed = True
        db_table = "rundown_snapshots"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["rundown"], name="idx_rs_rundown"),
        ]


class FormType(models.Model):
    """表单类型：一套「数据源 + 模板集合」的可维护定义。

    ``code`` 与 ``OutputTpl.kind`` 同值；``source`` 决定字段契约、可用格式
    与打印/导出时使用的数据装配器。内置三类由迁移写入。
    """

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=50)
    source = models.CharField(max_length=20, default="rundown")
    icon = models.CharField(max_length=40, default="bi-file-earmark-text")
    sortno = models.IntegerField(default=0)
    enabled = models.BooleanField(default=True)
    remark = models.CharField(max_length=255, default="")
    # 条目/稿件标题前缀：支持 {type} / {col} 令牌；随表单类型保存。
    title_prefix = models.CharField(max_length=60, default="{type}{col}")
    # 复制节目单的纯文本模板：头部与条目各一行，支持 {sitename}/{colname} 等令牌。
    text_head = models.CharField(
        max_length=200, default="{sitename}{colname}（{date}），时长{duration}，节目单如下。")
    text_item = models.CharField(max_length=120, default="{seq}. {title}")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = True
        db_table = "form_type"
        ordering = ["sortno", "id"]


class StaticToken(models.Model):
    """全局静态填充令牌（键值对，供所有表单类型的模板使用）。

    ``key`` 不含大括号，模板中写作 ``{key}``；内置令牌优先，静态值只补位。
    """

    key = models.CharField(max_length=30, unique=True)
    label = models.CharField(max_length=50, default="")
    value = models.CharField(max_length=255, default="")
    enabled = models.BooleanField(default=True)
    sortno = models.IntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = True
        db_table = "static_token"
        ordering = ["sortno", "key"]


class OutputTpl(models.Model):
    """外部产出模板（Word / Excel 文件），同一单据与格式可存多套。

    实际生效的是 ``is_default=True`` 的那套；未设默认时取 id 最小的一套；
    都没有时回退到旧版固定路径文件（`MEDIA_ROOT/xxx_template.docx`）。
    """

    id = models.AutoField(primary_key=True)
    kind = models.CharField(max_length=20)
    fmt = models.CharField(max_length=10)
    name = models.CharField(max_length=50)
    file = models.FileField(upload_to="output_tpl/%Y%m")
    # ODT/ODS 上传时保留原始文件；下载模板默认返回它，避免 DOCX/ODF 往返。
    source_file = models.FileField(
        upload_to="output_tpl/source/%Y%m", blank=True, default="")
    # 列表式模板的预留行处理：keep=保留空行并继续编号，trim=删除未用空行。
    reserve_policy = models.CharField(max_length=10, default="keep")
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = True
        db_table = "output_tpl"
        ordering = ["-is_default", "id"]
        indexes = [
            models.Index(fields=["kind", "fmt"], name="idx_output_tpl_kind_fmt"),
        ]


class DocRevision(models.Model):
    """稿件修改记录（版本历史与差异）。"""

    KIND_CREATE = "create"
    KIND_EDIT = "edit"
    KIND_ROLLBACK = "rollback"
    KIND_CHOICES = (
        (KIND_CREATE, "新建"),
        (KIND_EDIT, "修改"),
        (KIND_ROLLBACK, "回滚"),
    )

    id = models.AutoField(primary_key=True)
    doc = models.ForeignKey(
        Doc, on_delete=models.CASCADE, db_column="doc_id", related_name="+"
    )
    ver = models.IntegerField()
    editor = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="editor_id", related_name="+",
    )
    editor_name = models.CharField(max_length=20, default="")
    edit_time = NaiveDateTimeField()
    diff_html = models.TextField(null=True, blank=True)
    content = models.TextField(null=True, blank=True)
    kind = models.CharField(
        max_length=16, choices=KIND_CHOICES, default=KIND_EDIT, db_default=KIND_EDIT
    )
    note = models.CharField(max_length=255, blank=True, default="", db_default="")

    class Meta:
        managed = True
        db_table = "doc_revisions"
        ordering = ["doc", "-ver"]
        indexes = [
            models.Index(fields=["doc"], name="FK_rev_doc"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["doc", "ver"], name="uniq_doc_revision_ver",
            ),
        ]


class ReviewPreset(models.Model):
    """审核不通过时的常用意见（按流程设置页维护，逐条排序展示）。"""

    id = models.AutoField(primary_key=True)
    text = models.CharField(max_length=100, unique=True)
    sortno = models.IntegerField(default=0, db_default=0)

    class Meta:
        managed = True
        db_table = "review_presets"
        ordering = ["sortno", "id"]

    def __str__(self) -> str:
        return self.text or f"#{self.id}"


class DocReview(models.Model):
    """稿件审核流水（只写不改）：记录每个阶段/轮次的通过、不通过与重新提交。

    阶段与审核人字段保存快照，后续调整流程或删除账号不影响历史可读性；
    审核意见对稿件作者与读者公开可见，通过稿件编辑页/审核记录展示。
    """

    DECISION_APPROVE = "approve"
    DECISION_REJECT = "reject"
    DECISION_RESUBMIT = "resubmit"
    DECISION_CORRECT = "correct"
    DECISION_CHOICES = (
        (DECISION_APPROVE, "通过"),
        (DECISION_REJECT, "未通过"),
        (DECISION_RESUBMIT, "重新提交"),
        (DECISION_CORRECT, "状态更正"),
    )

    id = models.AutoField(primary_key=True)
    doc = models.ForeignKey(
        Doc, on_delete=models.CASCADE, db_column="doc_id", related_name="reviews"
    )
    round = models.IntegerField(default=1)
    stage_order = models.PositiveSmallIntegerField(default=1)
    stage_key = models.CharField(max_length=40, default="")
    stage_name = models.CharField(max_length=40, default="")
    decision = models.CharField(max_length=10, choices=DECISION_CHOICES)
    reviewer = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="reviewer_id", related_name="+",
    )
    reviewer_name = models.CharField(max_length=20, default="")
    comment = models.TextField(blank=True, default="")
    doc_ver = models.IntegerField(default=0)
    created_at = NaiveDateTimeField()

    class Meta:
        managed = True
        db_table = "doc_reviews"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["doc"], name="idx_doc_review_doc"),
        ]


class DocReviewEdit(models.Model):
    """审核意见订正留痕：审核流水只追加，意见订正保留每次原/新文本。"""

    id = models.AutoField(primary_key=True)
    review = models.ForeignKey(
        DocReview, on_delete=models.CASCADE, db_column="review_id",
        related_name="edits",
    )
    editor = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="editor_id", related_name="+",
    )
    editor_name = models.CharField(max_length=20, default="")
    before_comment = models.TextField(blank=True, default="")
    after_comment = models.TextField(blank=True, default="")
    reason = models.CharField(max_length=200, blank=True, default="")
    created_at = NaiveDateTimeField()

    class Meta:
        managed = True
        db_table = "doc_review_edits"
        ordering = ["id"]
        indexes = [
            models.Index(fields=["review"], name="idx_doc_review_edit_review"),
        ]


class SiteSetting(models.Model):
    """键值型站点设置（平台名/配色/评分上限等）。"""

    setting_key = models.CharField(max_length=50, primary_key=True)
    setting_value = models.CharField(max_length=255)

    class Meta:
        managed = True
        db_table = "site_settings"


class DocReporter(models.Model):
    """稿件-记者分配与评分（复合主键 + 真外键）。"""

    pk = models.CompositePrimaryKey("doc", "user")
    doc = models.ForeignKey(
        Doc, db_column="doc_id", on_delete=models.CASCADE, related_name="+"
    )
    user = models.ForeignKey(
        OAUser, db_column="user_id", on_delete=models.CASCADE, related_name="+"
    )
    score = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)

    class Meta:
        managed = True
        db_table = "doc_reporters"
        indexes = [
            # 与旧库的 FK_dr_user 对齐：按记者反查参与稿件
            models.Index(fields=["user"], name="FK_dr_user"),
        ]


class DocEditLock(models.Model):
    """编辑锁（心跳续约，复合主键）。"""

    pk = models.CompositePrimaryKey("doc", "user")
    doc = models.ForeignKey(
        Doc, db_column="doc_id", on_delete=models.CASCADE, related_name="+"
    )
    user = models.ForeignKey(
        OAUser, db_column="user_id", on_delete=models.CASCADE, related_name="+"
    )
    user_name = models.CharField(max_length=20, default="")
    hb_time = NaiveDateTimeField()

    class Meta:
        managed = True
        db_table = "doc_edit_locks"
        indexes = [
            models.Index(fields=["doc_id"], name="idx_lock_doc"),
        ]


class DocEditTabLock(models.Model):
    """按「稿件 + 用户 + 标签页」维度的编辑软锁。

    旧 `DocEditLock` 仍保留一个版本用于回滚；新代码只写这张表。
    同一用户多标签/多窗口各占一行，关闭或保存一个标签页不会释放另一个。
    """

    doc = models.ForeignKey(
        Doc, db_column="doc_id", on_delete=models.CASCADE, related_name="+"
    )
    user = models.ForeignKey(
        OAUser, db_column="user_id", on_delete=models.CASCADE, related_name="+"
    )
    tab_key = models.CharField(max_length=64)
    user_name = models.CharField(max_length=20, default="")
    hb_time = NaiveDateTimeField()

    class Meta:
        managed = True
        db_table = "doc_edit_tab_locks"
        indexes = [
            models.Index(fields=["doc_id"], name="idx_tablock_doc"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["doc", "user", "tab_key"], name="uniq_lock_doc_user_tab",
            ),
        ]


class DocOldMap(models.Model):
    """旧系统记录号 → 新库稿件 映射（迁移对账用）。"""

    old_id = models.IntegerField(primary_key=True)
    doc_id = models.IntegerField(unique=True)
    old_reporter = models.IntegerField(null=True, blank=True)
    migrated_at = NaiveDateTimeField()

    class Meta:
        managed = True
        db_table = "doc_old_map"


class ApiToken(models.Model):
    """对外只读 API 的令牌（明文只在签发时显示一次，库里只存 SHA-256）。

    两类凭据：
    - service（服务令牌）：不绑定用户，scope 表示能力，data_scope 表示行级可见范围；
      旧 token 的空 data_scope 兼容为全站。
    - pat（个人访问令牌）：绑定 OAUser；data_scope 不生效，鉴权时按用户当前身份组
      权限实时推导（见 core.api.policy.DataScope），账号停用/删除即失效。
    """

    KIND_SERVICE = "service"
    KIND_PAT = "pat"
    KIND_CHOICES = (
        (KIND_SERVICE, "服务令牌"),
        (KIND_PAT, "个人令牌"),
    )

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=50)
    token_hash = models.CharField(max_length=64, unique=True)
    kind = models.CharField(
        max_length=10, choices=KIND_CHOICES, default=KIND_SERVICE, db_default=KIND_SERVICE,
    )
    user = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="user_id", related_name="api_tokens",
    )
    scopes = models.CharField(max_length=255, default="docs.read")
    # 行级可见范围；schema 见 core.api.policy。空对象按旧行为解释为全站；
    # PAT 不使用该字段（鉴权时按用户组实时推导）。
    data_scope = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="created_by", related_name="+",
    )
    created_at = NaiveDateTimeField()
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)
    last_used_at = NaiveDateTimeField(null=True, blank=True)
    expires_at = NaiveDateTimeField(null=True, blank=True)
    revoked = models.BooleanField(default=False, db_default=False)

    class Meta:
        managed = True
        db_table = "api_token"
        ordering = ["id"]
        indexes = [
            models.Index(fields=["kind", "user"], name="idx_api_token_kind_user"),
        ]

    def __str__(self) -> str:
        return f"#{self.id} {self.name}"


class ApiTokenAudit(models.Model):
    """API 令牌授权变更审计；不记录明文 token。"""

    token = models.ForeignKey(
        ApiToken, on_delete=models.CASCADE, db_column="token_id", related_name="+"
    )
    actor = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="actor_id", related_name="+",
    )
    actor_name = models.CharField(max_length=50, default="")
    action = models.CharField(max_length=20)
    before_json = models.JSONField(default=dict, blank=True)
    after_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = True
        db_table = "api_token_audit"
        ordering = ["-id"]


class OAuthClient(models.Model):
    """OAuth 2.0 客户端登记：公开客户端走 PKCE/设备码，机密客户端校验 secret。

    允许的 scope 上限保存在 `allowed_scopes`；用户同意时再与本人身份组权限取交集。
    客户端密钥只存 SHA-256，明文仅在创建时显示一次。
    """

    id = models.AutoField(primary_key=True)
    client_id = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=80)
    secret_hash = models.CharField(max_length=64, blank=True, default="")
    is_public = models.BooleanField(default=True, db_default=True)
    redirect_uris = models.JSONField(default=list, blank=True)
    allowed_scopes = models.CharField(max_length=255, default="docs.read")
    enabled = models.BooleanField(default=True, db_default=True)
    created_by = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="created_by", related_name="+",
    )
    created_at = NaiveDateTimeField()
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    class Meta:
        managed = True
        db_table = "oauth_client"
        ordering = ["id"]

    def __str__(self) -> str:
        return self.name or self.client_id


class OAuthGrant(models.Model):
    """用户对某客户端的授权同意记录；撤销后 `revoked_at` 非空并吊销其令牌。"""

    id = models.AutoField(primary_key=True)
    user = models.ForeignKey(
        OAUser, on_delete=models.CASCADE, db_column="user_id", related_name="+"
    )
    client = models.ForeignKey(
        OAuthClient, on_delete=models.CASCADE, db_column="client_id", related_name="+"
    )
    scopes = models.CharField(max_length=255, default="")
    created_at = NaiveDateTimeField()
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)
    revoked_at = NaiveDateTimeField(null=True, blank=True)

    class Meta:
        managed = True
        db_table = "oauth_grant"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "client"], name="uniq_oauth_grant_user_client"
            ),
        ]


class OAuthCode(models.Model):
    """授权码（Authorization Code + PKCE）：只存哈希，5 分钟一次性。"""

    id = models.AutoField(primary_key=True)
    code_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(
        OAuthClient, on_delete=models.CASCADE, db_column="client_id", related_name="+"
    )
    user = models.ForeignKey(
        OAUser, on_delete=models.CASCADE, db_column="user_id", related_name="+"
    )
    scopes = models.CharField(max_length=255, default="")
    redirect_uri = models.CharField(max_length=500, blank=True, default="")
    code_challenge = models.CharField(max_length=128, blank=True, default="")
    code_challenge_method = models.CharField(max_length=10, blank=True, default="")
    expires_at = NaiveDateTimeField()
    used_at = NaiveDateTimeField(null=True, blank=True)
    created_at = NaiveDateTimeField()

    class Meta:
        managed = True
        db_table = "oauth_code"
        ordering = ["-id"]


class OAuthDeviceCode(models.Model):
    """设备授权码（RFC 8628）：扩展在 OA 页面确认后，用 device_code 换取令牌。"""

    id = models.AutoField(primary_key=True)
    device_code_hash = models.CharField(max_length=64, unique=True)
    user_code = models.CharField(max_length=16, unique=True)
    client = models.ForeignKey(
        OAuthClient, on_delete=models.CASCADE, db_column="client_id", related_name="+"
    )
    scopes = models.CharField(max_length=255, default="")
    user = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="user_id", related_name="+",
    )
    status = models.CharField(max_length=12, default="pending")
    granted_scopes = models.CharField(max_length=255, blank=True, default="")
    expires_at = NaiveDateTimeField()
    interval_seconds = models.IntegerField(default=5)
    created_at = NaiveDateTimeField()
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    class Meta:
        managed = True
        db_table = "oauth_device_code"
        ordering = ["-id"]


class OAuthToken(models.Model):
    """OAuth access/refresh 令牌（只存哈希）；refresh 轮换，旧值复用吊销整条 family。"""

    id = models.AutoField(primary_key=True)
    access_hash = models.CharField(max_length=64, unique=True)
    refresh_hash = models.CharField(max_length=64, unique=True)
    family_id = models.CharField(max_length=32, db_index=True)
    client = models.ForeignKey(
        OAuthClient, on_delete=models.CASCADE, db_column="client_id", related_name="+"
    )
    user = models.ForeignKey(
        OAUser, on_delete=models.CASCADE, db_column="user_id", related_name="+"
    )
    scopes = models.CharField(max_length=255, default="")
    access_expires_at = NaiveDateTimeField()
    refresh_expires_at = NaiveDateTimeField()
    refresh_rotated_at = NaiveDateTimeField(null=True, blank=True)
    revoked = models.BooleanField(default=False, db_default=False)
    last_used_at = NaiveDateTimeField(null=True, blank=True)
    created_at = NaiveDateTimeField()

    class Meta:
        managed = True
        db_table = "oauth_token"
        ordering = ["id"]
        indexes = [
            models.Index(fields=["family_id"], name="idx_oauth_token_family"),
            models.Index(fields=["user", "client"], name="idx_oauth_token_user_client"),
        ]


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
    created_at = NaiveDateTimeField()
    user = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="user_id", related_name="+",
    )
    user_name = models.CharField(max_length=64, default="")
    action = models.CharField(max_length=16)      # archive / restore / include
    mode = models.CharField(max_length=16, default="")   # reporter / date / site
    cond_text = models.CharField(max_length=255, default="")
    doc_count = models.IntegerField(default=0)
    reporter_ids = models.CharField(max_length=255, default="")  # 逗号分隔，便于回溯
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)

    class Meta:
        managed = True
        db_table = "doc_pool_log"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["created_at"], name="idx_pool_log_time"),
        ]


class SystemLog(models.Model):
    """系统操作日志：跨模块的成功写操作摘要（只写不改）。

    稿件级编辑与审核继续由 `DocRevision` / `DocReview`（稿件记录页）承载；
    这里记录站点配置、账号权限、审核流程、内容资源、存储池、API 令牌与回收站
    等高风险管理动作。操作人与对象名保存快照，不记录密码、令牌明文与稿件正文。
    """

    id = models.BigAutoField(primary_key=True)
    created_at = NaiveDateTimeField()
    actor = models.ForeignKey(
        OAUser, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="actor_id", related_name="+",
    )
    actor_name = models.CharField(max_length=64, default="")
    category = models.CharField(max_length=24)
    action = models.CharField(max_length=32)
    summary = models.CharField(max_length=255, default="")
    target_type = models.CharField(max_length=32, default="")
    target_id = models.BigIntegerField(null=True, blank=True)
    target_label = models.CharField(max_length=128, default="")
    detail = models.JSONField(default=dict, blank=True)

    class Meta:
        managed = True
        db_table = "system_log"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["created_at"], name="idx_system_log_time"),
            models.Index(fields=["category", "-id"], name="idx_system_log_cat"),
        ]


class DocCleanLog(models.Model):
    """稿件二次清洗台账：每稿每次清洗一笔，保存全文快照供按 `log_id` 回滚。

    `DocRevision` 只在纯文本变化时留修订；HTML 残渣（如空 `<o:p>`）清理不涨版，
    这类「不涨版但仍改了正文」的动作只能靠本表追溯。回滚不直接删除原记录，
    而是另写一笔 `action=rollback`，原记录置 `rolled_back_at`，审计链保持完整。
    """

    id = models.AutoField(primary_key=True)
    doc = models.ForeignKey(
        Doc, null=True, blank=True, on_delete=models.SET_NULL,
        db_column="doc_id", related_name="+",
    )
    action = models.CharField(max_length=10)            # apply / rollback
    mode = models.CharField(max_length=10)              # safe / repair
    score = models.IntegerField(default=0)
    rules = models.CharField(max_length=200, default="")  # 命中规则 code，逗号分隔
    ver_before = models.IntegerField(default=0)
    ver_after = models.IntegerField(default=0)
    before_content = models.TextField(null=True, blank=True)
    after_content = models.TextField(null=True, blank=True)
    operator = models.CharField(max_length=50, default="")
    created_at = NaiveDateTimeField()
    rolled_back_at = NaiveDateTimeField(null=True, blank=True)

    class Meta:
        managed = True
        db_table = "doc_clean_log"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["doc"], name="idx_clean_log_doc"),
            models.Index(fields=["created_at"], name="idx_clean_log_time"),
        ]


class WeChatStyle(models.Model):
    """编发主题：在内置预设上覆盖全局参数、元素样式与标记块样式。

    `tokens` 保存全局参数，`elements` 按标题/段落等元素保存属性级覆盖，未填写
    的项继承全局正文与 `base` 预设；`markers` 按关键词保存分块样式（色块、
    色条、卡片、字号/文字颜色/加粗等）。平台/标签留空表示不限制；扩展按
    `sortno, id` 取首个命中的启用主题，未命中回退内置预设。
    """

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=60, unique=True)
    # 预置方案标记：standard / magazine / brief；自定义主题为空。
    slug = models.CharField(max_length=20, unique=True, null=True, blank=True)
    base = models.CharField(max_length=20, default="standard")
    description = models.CharField(max_length=200, blank=True, default="")
    basis = models.CharField(max_length=200, blank=True, default="")
    summary = models.CharField(max_length=200, blank=True, default="")
    tokens = models.JSONField(default=dict, blank=True)
    elements = models.JSONField(default=dict, blank=True)
    markers = models.JSONField(default=dict, blank=True)
    # 组件外观白名单配置与基础槽位样式（预置方案保存可编辑的基础排版规则）。
    components = models.JSONField(default=dict, blank=True)
    # 装饰槽配置（标题/分隔线/署名），只允许白名单素材、短文字与 #RRGGBB。
    decorations = models.JSONField(default=dict, blank=True)
    styles = models.JSONField(default=dict, blank=True)
    platforms = models.ManyToManyField(
        Platform, blank=True, related_name="wechat_styles",
    )
    tags = models.ManyToManyField(
        Tag, blank=True, related_name="wechat_styles",
    )
    enabled = models.BooleanField(default=True)
    sortno = models.IntegerField(default=0)
    created_at = NaiveDateTimeField()
    updated_at = NaiveDateTimeField()

    class Meta:
        managed = True
        db_table = "wechat_style"
        ordering = ["sortno", "id"]
        indexes = [
            models.Index(fields=["enabled", "sortno"], name="idx_wechat_style_order"),
        ]
