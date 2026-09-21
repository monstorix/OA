<% @language="vbscript" %>
<%
' keepalive.asp — 会话保活探针（全角色，供登录态页面定时 fetch）
' 仅轻触 ASP 会话以防闲置过期（引擎会话固定 20 分钟闲置失效且 Session.Timeout
' 不可调）：DocEdit 每 10 分钟调用一次，其余登录页由 ui.js 每 8 分钟轮询，
' 保证「浏览器开着就会话不断」。不触数据库、不含敏感信息；
' 会话已失效时返回 ok:false（绝不重定向），由前端呈现友好引导。
Response.ContentType = "application/json"
Response.Charset = "utf-8"
Response.Expires = -1
If Session("jb") & "" = "" Then
    Response.Write "{""ok"":false}"
Else
    Response.Write "{""ok"":true}"
End If
%>
