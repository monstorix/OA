<% @language="vbscript" %>
<%
' keepalive.asp — 会话保活探针（全角色，供登录态页面定时 fetch）
' 仅轻触 ASP 会话以防闲置过期（引擎会话固定 20 分钟闲置失效且 Session.Timeout
' 不可调）：DocEdit 每 10 分钟调用一次，其余登录页由 ui.js 每 8 分钟轮询，
' 保证「浏览器开着就会话不断」。不触数据库、不含敏感信息；
' 会话已失效时返回 ok:false（绝不重定向），由前端呈现友好引导。
' 【防缓存强制化】生产 nginx/Linux 链路实测：Expires=-1 被折算为"未来 8 小时"
' （Windows 引擎为 Date-60s），Cache-Control: private 挡不住浏览器按 Expires
' 判定新鲜度——一次会话确已失效时的 {"ok":false} 被缓存后，该浏览器此后 8 小时
' 每次探测都命中缓存假值：过期横幅常驻、保存被误拦，重登复测也读到缓存假值。
' no-store 一票否决任何层级的缓存存储，前端 fetch 另带 cache:'no-store' 双保险。
Response.ContentType = "application/json"
Response.Charset = "utf-8"
Response.CacheControl = "no-store"
Response.AddHeader "Pragma", "no-cache"
Response.Expires = -1
If Session("jb") & "" = "" Then
    Response.Write "{""ok"":false}"
Else
    Response.Write "{""ok"":true}"
End If
%>
