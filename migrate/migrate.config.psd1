# =====================================================================
# migrate.config.psd1 -- 旧系统迁移工具包【唯一配置】
#
#   * 只改这个文件，不要改脚本里的默认值；`migrate.cmd check` 会核对本文件
#     与三个 Access 模块（.bas）里的 CFG_/TBL_/FLD_ 常量，不一致会直接报错。
#   * 【口令不写进本文件】运行前设置环境变量（详见 migrate/README.md）：
#         set MYSQL_PWD=你的口令            只在当前命令行窗口有效（推荐）
#         setx MIGRATE_DBPASS 你的口令      写入用户环境变量（本机其他程序可读，谨慎）
#   * 路径务必写完整；建议全部放在同一工作盘（如 D:\Migrate）。
# =====================================================================
@{

    # ---------- 路径 ----------
    SourceMdb     = 'D:\Migrate\g3.mdb'                     # 旧系统 Access 库的【副本】（第 ① ② ③ 步都在副本上运行）
    ExportedFiles = 'D:\Migrate\ExportedFiles'              # 第 ② 步导出 .doc 的目录 = ExportOLE.bas 的 CFG_OUT_DIR
    WorkDir       = 'D:\Migrate\doc_work'                   # 第 ⑤ 步转换中间文件与日志
    OutDir        = 'D:\Migrate\out'                        # 本工具包的 SQL/报告集中输出目录
    MetaSql       = 'D:\Migrate\out\import_meta.sql'        # = ExportDocMeta.bas 的 CFG_OUT_SQL
    MetaReport    = 'D:\Migrate\out\meta_report.txt'        # = ExportDocMeta.bas 的 CFG_OUT_REPORT
    ContentSql    = 'D:\Migrate\out\import_content.sql'     # 第 ⑤ 步生成的正文 SQL

    # ---------- 数据库（口令见文件头说明，不在此处）----------
    DbHost      = '127.0.0.1'
    DbPort      = 3306
    DbName      = 'gjxt'          # 站点数据库名
    DbUser      = 'root'
    TargetTable = 'doc_old'       # 中间表（安装向导已建）= ExportDocMeta.bas 的 CFG_TARGET_TABLE
    DocTable    = 'Doc'           # 旧库稿件表 = ExportOLE/ExportDocMeta 的 CFG_TABLE*、DataMigrate 的 TBL_DOC
    UserTable   = 'oauser'        # 旧库用户表 = DataMigrate.bas 的 TBL_USER
    DocIdCol    = 'id'            # 旧库主键列 = ExportOLE 的 CFG_ID_COL、DataMigrate 的 FLD_DOC_ID
    BlobCol     = 'DocContent'    # 旧库正文字段 = ExportOLE.bas 的 CFG_BLOB_COL
    UserIdCol   = 'ID'            # 旧库用户主键列 = DataMigrate.bas 的 FLD_USER_ID
    UserNameCol = 'UserName'      # 旧库用户名列 = DataMigrate.bas 的 FLD_USER_NAME

    # ---------- 工具与运行参数 ----------
    MysqlExe         = 'mysql'    # 不在 PATH 时写完整路径，如 'C:\Program Files\MariaDB 10.6\bin\mysql.exe'
    WordRestartEvery = 500        # 每转换多少份重启一次 Word 实例（防 Word 长时间运行后卡死）
    Partitions       = 1          # 并行分片数：>1 会同时开多个 Word 实例，按 CPU/内存谨慎启用
}
