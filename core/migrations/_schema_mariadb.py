"""MariaDB 初始结构（冻结副本）。

来源：`SHOW CREATE TABLE`（2026-11-05 开发库），去掉 `AUTO_INCREMENT=` 起始值、
补齐 `IF NOT EXISTS`、去掉旧站遗留列 `oauser.urole` / `sflk`、补上模型声明的
`ck_doc_ver` / `ck_doc_pool` 检查约束。

为什么冻结 DDL 而不是在 migration 里 import 现模型：
- migration 必须可重放。直接 import `core.models` 会让未来改模型时改变 0001 的建表结果，
  后续 migration 再 ALTER 就会撞「列已存在」；
- 生成列表达式（MariaDB 3 参数 `regexp_replace`）与 FULLTEXT 本来就不是模型能表达的，
  与 HANDOVER/13 2.4 的 `RunSQL` 方案一致。

**这是阶段 1（MariaDB）的副本**。阶段 2 切 PostgreSQL 时另建
`_schema_postgres.py`（生成列补 `'g'`、FULLTEXT 改 pg_trgm），不要改本文件。
"""

TABLES = (
    (
        "oauser",
        """CREATE TABLE IF NOT EXISTS `oauser` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `username` varchar(20) DEFAULT NULL,
  `password` varchar(225) DEFAULT NULL,
  `sec_q` varchar(100) DEFAULT NULL,
  `sec_a` varchar(225) DEFAULT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "tags",
        """CREATE TABLE IF NOT EXISTS `tags` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `name` varchar(50) NOT NULL,
  `color` varchar(7) NOT NULL DEFAULT '#E5ECF9',
  `kind` tinyint(4) NOT NULL DEFAULT 3,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_tags_name` (`name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "doc",
        """CREATE TABLE IF NOT EXISTS `doc` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `DocTitle` longtext DEFAULT NULL,
  `DocData` datetime DEFAULT NULL,
  `DocContent` longtext DEFAULT NULL,
  `gjdata` datetime DEFAULT NULL,
  `Reporter` int(11) DEFAULT NULL,
  `modder` int(11) DEFAULT NULL,
  `modtime` datetime DEFAULT NULL,
  `status` bigint(20) DEFAULT NULL,
  `type` bigint(20) DEFAULT NULL,
  `DocPlain` mediumtext GENERATED ALWAYS AS (regexp_replace(regexp_replace(coalesce(`DocContent`,''),'<[^>]+>',' '),'[[:space:]　]+','')) STORED,
  `ver` int(11) NOT NULL DEFAULT 1,
  `DocTitlePlain` mediumtext GENERATED ALWAYS AS (regexp_replace(coalesce(`DocTitle`,''),'[[:space:]　]+','')) STORED,
  `DocTitleTokens` mediumtext DEFAULT NULL,
  `DocTokens` mediumtext DEFAULT NULL,
  `deleted_at` datetime DEFAULT NULL,
  `deleted_by` int(11) DEFAULT NULL,
  `pool` tinyint(4) NOT NULL DEFAULT 0,
  `pool_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_doc_type_data` (`type`,`DocData`),
  KEY `idx_doc_data` (`DocData`),
  KEY `idx_doc_reporter` (`Reporter`),
  KEY `idx_doc_gjdata` (`gjdata`),
  KEY `idx_doc_deleted` (`deleted_at`),
  KEY `idx_doc_pool_id` (`pool`,`id`),
  FULLTEXT KEY `ft_doc_title_tokens` (`DocTitleTokens`),
  FULLTEXT KEY `ft_doc_tokens` (`DocTokens`),
  FULLTEXT KEY `ft_doc_both` (`DocTitleTokens`,`DocTokens`),
  CONSTRAINT `ck_doc_ver` CHECK (`ver` >= 1),
  CONSTRAINT `ck_doc_pool` CHECK (`pool` in (0,1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "docform_tpl",
        """CREATE TABLE IF NOT EXISTS `docform_tpl` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `name` varchar(50) NOT NULL,
  `headtext` varchar(100) NOT NULL DEFAULT '审播单',
  `rowdef` mediumtext NOT NULL,
  `paper` tinyint(4) NOT NULL DEFAULT 0,
  `headprefix` tinyint(4) NOT NULL DEFAULT 0,
  `remark` varchar(255) NOT NULL DEFAULT '',
  `titleprefix` varchar(60) NOT NULL DEFAULT '{type}{col}',
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "doc_old_map",
        """CREATE TABLE IF NOT EXISTS `doc_old_map` (
  `old_id` int(11) NOT NULL,
  `doc_id` int(11) NOT NULL,
  `old_reporter` int(11) DEFAULT NULL,
  `migrated_at` datetime NOT NULL,
  PRIMARY KEY (`old_id`),
  UNIQUE KEY `uq_oldmap_doc` (`doc_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "rundown_col",
        """CREATE TABLE IF NOT EXISTS `rundown_col` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `name` varchar(50) NOT NULL,
  `sortno` int(11) NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_rn_col` (`name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "rundown_tpl",
        """CREATE TABLE IF NOT EXISTS `rundown_tpl` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `name` varchar(50) NOT NULL,
  `scope` tinyint(4) NOT NULL DEFAULT 0,
  `cols` varchar(255) NOT NULL DEFAULT 'seq,colname,title,reporter,duration,source,remark',
  `headtext` varchar(100) NOT NULL DEFAULT '',
  `signline` varchar(255) NOT NULL DEFAULT '制作,审核',
  `signstyle` tinyint(4) NOT NULL DEFAULT 0,
  `paper` tinyint(4) NOT NULL DEFAULT 0,
  `defcol` varchar(50) NOT NULL DEFAULT '',
  `titleprefix` varchar(60) NOT NULL DEFAULT '{type}{col}',
  `headprefix` tinyint(4) NOT NULL DEFAULT 0,
  `txthead` varchar(200) NOT NULL DEFAULT '',
  `txtitem` varchar(120) NOT NULL DEFAULT '',
  `remark` varchar(255) NOT NULL DEFAULT '',
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "site_settings",
        """CREATE TABLE IF NOT EXISTS `site_settings` (
  `setting_key` varchar(50) NOT NULL,
  `setting_value` varchar(255) NOT NULL,
  PRIMARY KEY (`setting_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "doc_pool_log",
        """CREATE TABLE IF NOT EXISTS `doc_pool_log` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT,
  `created_at` datetime NOT NULL,
  `user_id` int(11) NOT NULL,
  `user_name` varchar(64) NOT NULL DEFAULT '',
  `action` varchar(16) NOT NULL,
  `mode` varchar(16) NOT NULL DEFAULT '',
  `cond_text` varchar(255) NOT NULL DEFAULT '',
  `doc_count` int(11) NOT NULL DEFAULT 0,
  `reporter_ids` varchar(255) NOT NULL DEFAULT '',
  `date_from` date DEFAULT NULL,
  `date_to` date DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_pool_log_time` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "doc_revisions",
        """CREATE TABLE IF NOT EXISTS `doc_revisions` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `doc_id` int(11) NOT NULL,
  `ver` int(11) NOT NULL,
  `editor_id` int(11) NOT NULL DEFAULT 0,
  `editor_name` varchar(20) NOT NULL DEFAULT '',
  `edit_time` datetime NOT NULL,
  `diff_html` mediumtext DEFAULT NULL,
  `content` mediumtext DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `FK_rev_doc` (`doc_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "rundown",
        """CREATE TABLE IF NOT EXISTS `rundown` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `rdate` date NOT NULL,
  `title` varchar(100) NOT NULL DEFAULT '',
  `tpl_id` int(11) NOT NULL DEFAULT 0,
  `status` tinyint(4) NOT NULL DEFAULT 0,
  `creator_id` int(11) NOT NULL DEFAULT 0,
  `creator_name` varchar(20) NOT NULL DEFAULT '',
  `create_time` datetime NOT NULL,
  `mod_time` datetime DEFAULT NULL,
  `remark` varchar(255) NOT NULL DEFAULT '',
  `colname` varchar(50) NOT NULL DEFAULT '',
  PRIMARY KEY (`id`),
  KEY `idx_rundown_date` (`rdate`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "rundown_item",
        """CREATE TABLE IF NOT EXISTS `rundown_item` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `rundown_id` int(11) NOT NULL,
  `sortno` int(11) NOT NULL DEFAULT 0,
  `item_type` tinyint(4) NOT NULL DEFAULT 1,
  `doc_id` int(11) DEFAULT NULL,
  `colname` varchar(50) NOT NULL DEFAULT '',
  `title` varchar(200) NOT NULL DEFAULT '',
  `reporter` varchar(100) NOT NULL DEFAULT '',
  `duration` varchar(20) NOT NULL DEFAULT '',
  `source` varchar(100) NOT NULL DEFAULT '',
  `remark` varchar(255) NOT NULL DEFAULT '',
  PRIMARY KEY (`id`),
  KEY `idx_ri_rundown` (`rundown_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "doc_reporters",
        """CREATE TABLE IF NOT EXISTS `doc_reporters` (
  `doc_id` int(11) NOT NULL,
  `user_id` int(11) NOT NULL,
  `score` decimal(4,1) DEFAULT NULL,
  PRIMARY KEY (`doc_id`,`user_id`),
  KEY `FK_dr_user` (`user_id`),
  CONSTRAINT `FK_dr_doc` FOREIGN KEY (`doc_id`) REFERENCES `doc` (`id`) ON DELETE CASCADE ON UPDATE NO ACTION,
  CONSTRAINT `FK_dr_user` FOREIGN KEY (`user_id`) REFERENCES `oauser` (`id`) ON DELETE CASCADE ON UPDATE NO ACTION
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "doc_tags",
        """CREATE TABLE IF NOT EXISTS `doc_tags` (
  `doc_id` int(11) NOT NULL,
  `tags_id` int(11) NOT NULL,
  PRIMARY KEY (`doc_id`,`tags_id`),
  KEY `FK_doc_tags_tags` (`tags_id`),
  CONSTRAINT `FK_doc_tags_t_doc` FOREIGN KEY (`doc_id`) REFERENCES `doc` (`id`) ON DELETE CASCADE ON UPDATE NO ACTION,
  CONSTRAINT `FK_doc_tags_tags` FOREIGN KEY (`tags_id`) REFERENCES `tags` (`id`) ON DELETE CASCADE ON UPDATE NO ACTION
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
    (
        "doc_edit_locks",
        """CREATE TABLE IF NOT EXISTS `doc_edit_locks` (
  `doc_id` int(11) NOT NULL,
  `user_id` int(11) NOT NULL,
  `user_name` varchar(20) NOT NULL DEFAULT '',
  `hb_time` datetime NOT NULL,
  PRIMARY KEY (`doc_id`,`user_id`),
  KEY `idx_lock_doc` (`doc_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    ),
)
