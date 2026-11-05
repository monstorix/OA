-- PostgreSQL 备份/恢复权限基线（HANDOVER/13 阶段 2）
--
-- 以 postgres 或库 owner 执行：
--     sudo -u postgres psql -d oa_prod -v ON_ERROR_STOP=1 -f tools/pg_grants.sql
--
-- 说明：
-- 1) GRANT ... ON ALL TABLES 只覆盖“执行当时已存在”的表；
--    手工新建 doc_edit_locks 这类表后必须重跑本脚本，否则 pg_dump 会报
--    permission denied for table ...（pg_dump 需要 ACCESS SHARE 锁，等价于 SELECT）。
-- 2) ALTER DEFAULT PRIVILEGES 只影响“未来由指定角色创建”的对象，且按创建者区分；
--    本库同时有 postgres / oa_prod 建表，所以两套都设置。

\set ON_ERROR_STOP on

-- 应用角色：现有对象（owner 本身已有，显式补一遍便于排查）
GRANT CONNECT, TEMPORARY ON DATABASE oa_prod TO oa_prod;
GRANT USAGE, CREATE ON SCHEMA public TO oa_prod;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO oa_prod;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO oa_prod;
GRANT ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public TO oa_prod;

-- 备份角色：只读
GRANT CONNECT ON DATABASE oa_prod TO oa_backup;
GRANT USAGE ON SCHEMA public TO oa_backup;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO oa_backup;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO oa_backup;

-- 手工创建的锁表归到应用角色，避免 owner 混乱
DO $$
BEGIN
    IF to_regclass('public.doc_edit_locks') IS NOT NULL THEN
        ALTER TABLE public.doc_edit_locks OWNER TO oa_prod;
    END IF;
END $$;

-- 未来由 oa_prod 创建的对象
ALTER DEFAULT PRIVILEGES FOR ROLE oa_prod IN SCHEMA public
    GRANT ALL PRIVILEGES ON TABLES TO oa_prod;
ALTER DEFAULT PRIVILEGES FOR ROLE oa_prod IN SCHEMA public
    GRANT ALL PRIVILEGES ON SEQUENCES TO oa_prod;
ALTER DEFAULT PRIVILEGES FOR ROLE oa_prod IN SCHEMA public
    GRANT SELECT ON TABLES TO oa_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE oa_prod IN SCHEMA public
    GRANT SELECT ON SEQUENCES TO oa_backup;

-- 未来由 postgres 手工创建的对象（例如临时补表）
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT SELECT ON TABLES TO oa_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT SELECT ON SEQUENCES TO oa_backup;

-- 校验：应为 t
SELECT has_table_privilege('oa_backup', 'public.doc_edit_locks', 'SELECT')
       AS backup_can_read_locks;
