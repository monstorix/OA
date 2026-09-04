<!--#include file="conn.asp" -->
<%
' 退出登录：复位在线标记（sflk）并销毁会话，返回登录页
Dim userId
userId = Session("user_id") & ""
If userId <> "" And IsNumeric(userId) Then
    conn.Execute "UPDATE oauser SET sflk=0 WHERE id=" & CLng(userId)
End If
Session.Abandon
Response.Redirect "login.asp"
Response.End
%>
