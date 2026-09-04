<%
' 数据库连接已统一为根目录的 MariaDB/MySQL 数据库（与根目录 conn.asp 一致）
Dim conn
Dim rs
Dim Strconn
Set conn = Server.CreateObject("ADODB.Connection")
Set rs = Server.CreateObject("ADODB.Recordset")
Strconn = "Driver=MySQL;Server=127.0.0.1;Port=3306;Database=gjxt;Uid=root;Pwd=bj10;"
conn.Open Strconn
%>
