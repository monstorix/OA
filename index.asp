<% @language="vbscript" %>
<%
' 入口页路由：未登录 → 登录页；已登录 → 系统首页（框架页）
' 旧版此页与 login.asp 共用同一套登录表单代码，现拆分为纯路由
If Session("jb") = "" Then
    Response.Redirect "login.asp"
Else
    Response.Redirect "guanli.asp"
End If
%>
