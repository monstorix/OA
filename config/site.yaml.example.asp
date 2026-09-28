<%
' ==================================================================
' config/site.yaml.asp — 站点核心配置（全站唯一配置来源）
' ------------------------------------------------------------------
' 采用 YAML 子集（两级 section.key: value）集中管理站点相关配置，
' 地位等同 WordPress 的 wp-config.php：升级系统时【请勿覆盖本文件】。
'
' 为何以 .asp 护壳：AxonASP 会把 .yaml/.toml 等未知扩展名当作静态文件
' 直接下发，数据库口令将随之泄露；包一层 ASP 定界符（内容置于 VBScript
' 注释中，行首以 "' " 前缀保护）后，任何直接访问只会得到空白输出。
'
' 数据库连接**不在此处**：G3DB 移植完成后，连接由引擎自身配置提供——
'   /opt/axonasp/config/axonasp.toml 的 [g3db] 段（mysql_host/mysql_port/mysql_user/
'   mysql_pass/mysql_database），或等价的 MYSQL_HOST/MYSQL_PORT/MYSQL_USER/
'   MYSQL_PASS/MYSQL_DATABASE 环境变量；代码侧用 G3DB.OpenFromEnv 读取。
' 此处只保留 database.adodb 一个开关（off=不使用 ADODB 回退路径，为当前唯一运行形态）。
'
' 修改方式（任选其一，均立即生效）：
'   1. 管理中心 → 站点信息（admin_site.asp）在线修改站点名称；数据库连接另有自检按钮；
'   2. 直接编辑本文件（保持两级缩进 + 冒号 + 空格 + 值的写法）。
' ==================================================================
' site:
'   name: 融媒体稿件系统
'   score_total: 8
' database:
'   adodb: off
'          ↑ CONN_MODE：off（当前唯一运行形态——ADODB 退役，conn 为响亮失败 stub，
'            全站走 G3DB）；eager / lazy 为历史形态，连接参数既已不在本文件，
'            切回它们也拼不出 DSN，仅保留代码分支。缺省/非法值一律按 off 处理。
%>
