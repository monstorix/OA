<% @language="vbscript" %>
<%
' keepalive.asp — 会话保活探针（全角色，供长驻编辑页定时 fetch）
' 仅轻触 ASP 会话以防闲置过期（默认闲置 20 分钟即失效，撰写长稿时
' 由 DocEdit 每 10 分钟调用一次本页续期）；不触数据库、不含敏感信息。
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
