<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<%
' 新稿件异步检查接口：供稿件列表页（gjgl.asp）以 XHR 轻量轮询，
' 替代旧的定时整页刷新 + 提示音机制，降低数据库压力。
' 入参：since —— 客户端已知的最大稿件ID
' 返回：JSON {"ok":true,"cnt":N,"maxId":M}（cnt 为 since 之后的新稿件数）；
'       会话已失效时返回 {"ok":false}（不重定向——XHR 侧据此停止轮询并提示）
' 仅编辑/管理员参与提醒：记者无需被提醒自己上传的稿件，直接返回 cnt=0
' 查询均为索引覆盖的极轻量操作（MAX/COUNT 各一条，无全表扫描）
Dim since, cnt, maxId, rs, role
role = Session("jb") & ""

Response.ContentType = "application/json"
Response.Charset = "utf-8"
' 【防缓存强制化】GET 轮询禁缓存：生产 nginx/Linux 链路 Expires=-1 被折算为未来
' 8 小时（详见 keepalive.asp 头注）——新稿提醒被缓存后既停更、也失去保活作用
Response.CacheControl = "no-store"
Response.AddHeader "Pragma", "no-cache"
Response.Expires = -1

If role = "" Then
    conn.Close
    Set conn = Nothing
    Response.Write "{""ok"":false}"
    Response.End
End If

since = Request.QueryString("since") & ""
If since = "" Or Not IsNumeric(since) Then
    since = 0
Else
    since = CLng(since)
End If

cnt = 0
maxId = since

If role = "bj" Or role = "admin" Then
    Set rs = conn.Execute("SELECT COALESCE(MAX(id), 0) AS maxId FROM doc")
    maxId = CLng(rs("maxId"))
    rs.Close
    Set rs = Nothing
    If maxId > since Then
        Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM doc WHERE id > " & since)
        cnt = CLng(rs("cnt"))
        rs.Close
        Set rs = Nothing
    End If
End If

conn.Close
Set conn = Nothing

Response.Write "{""ok"":true,""cnt"":" & cnt & ",""maxId"":" & maxId & "}"
%>
