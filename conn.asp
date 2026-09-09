<%
Option Explicit
' 连接参数说明：Driver=MySQL 为 Windows ODBC 驱动写法；若站点迁移到
' Linux（AxonASP），请按其文档调整此行驱动前缀（其余参数不变），仅改本文件即可。
Dim conn
Set conn = Server.CreateObject("ADODB.Connection")
conn.ConnectionString =  "Driver=MySQL;Server=127.0.0.1;Port=3306;Database=gjxt;Uid=root;Pwd=bj10;"
conn.Open
%>

