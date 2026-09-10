<%
Option Explicit
' 连接参数说明：Driver=MySQL 为 Windows ODBC 驱动写法；若站点迁移到
' Linux（AxonASP），请按其文档调整此行驱动前缀（其余参数不变），仅改本文件即可。
' connReady 标志：连接失败时页面可据此跳转 install.asp 引导安装（而非 500 报错）。
Dim conn, connReady
connReady = False
On Error Resume Next
Set conn = Server.CreateObject("ADODB.Connection")
conn.ConnectionString =  "Driver=MySQL;Server=127.0.0.1;Port=3306;Database=gjxt;Uid=root;Pwd=bj10;"
conn.Open
If Err.Number = 0 Then connReady = True
Err.Clear
On Error GoTo 0
%>

