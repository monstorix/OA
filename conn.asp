<%
Option Explicit
Dim conn
Set conn = Server.CreateObject("ADODB.Connection")
conn.ConnectionString =  "Driver=MySQL;Server=127.0.0.1;Port=3306;Database=gjxt;Uid=root;Pwd=bj10;"
conn.Open
%>

