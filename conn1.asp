<%
' 数据库连接已统一为根目录的 MariaDB/MySQL 数据库（与根目录 conn.asp 一致）
' 注：本文件当前无任何页面引用，保留仅为兼容历史 include
Dim MM_conn_bargain_STRING
Dim conn
Dim connstr
MM_conn_bargain_STRING = "Driver=MySQL;Server=127.0.0.1;Port=3306;Database=gjxt;Uid=root;Pwd=bj10;"
connstr = MM_conn_bargain_STRING
Set conn = Server.CreateObject("ADODB.Connection")
conn.Open connstr
%>
