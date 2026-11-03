<% @language="vbscript" %>
<%
' 入口页路由：未登录 → 登录页；已登录 → 稿件列表（系统首页）
If Session("jb") = "" Then
    Response.Redirect "login.asp"
Else
    Response.Redirect "gjgl.asp"
End If
%>
