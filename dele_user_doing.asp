<% @language="vbscript" %>
<!--#include file="conn.asp"-->
<%
' 删除用户（管理员）：只执行删除操作
' 注：原版本在删除前查询了不存在的“单位”列（Access 遗留 schema）且读取结果未被使用，已移除
If Session("jb") <> "admin" Then
    Response.Redirect "index.asp"
    Response.End
End If

Dim del_id, strSql
del_id = Request.QueryString("del_id")
If del_id = "" Or Not IsNumeric(del_id) Then
    Response.Redirect "userlist.asp"
    Response.End
End If

strSql = "DELETE FROM oauser WHERE id=" & del_id
conn.Execute strSql

Response.Redirect "userlist.asp"
%>
