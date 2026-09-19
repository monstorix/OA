<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<%
' docpreview.asp — 稿件正文快速预览（集中计分页弹窗 iframe 用，仅编辑/管理员）
' 输出纯正文 HTML（doc.DocContent），iframe 以 sandbox（无 allow-scripts）嵌入，
' 内容中的任何脚本均被浏览器禁用，杜绝富文本携带脚本的风险。
' 供所有已登录角色调用：搜索页记者对非本人稿件「仅可预览」的载体即本页
' （sandbox 禁脚本 + 纯正文输出，不暴露任何元数据与写入口）。
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If

Dim id, rs, t
id = Request.QueryString("id")
If id = "" Or Not IsNumeric(id) Then
    id = 0
Else
    id = CLng(id)
End If

t = ""
If id <> 0 Then
    Set rs = conn.Execute("SELECT DocContent FROM doc WHERE id=" & id)
    If Not rs.EOF Then t = rs("DocContent") & ""
    rs.Close
    Set rs = Nothing
End If
conn.Close
Set conn = Nothing

Response.ContentType = "text/html"
Response.Charset = "utf-8"
%>
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>稿件预览</title>
<style>
  body { font-family: "IBM Plex Sans", "Microsoft YaHei", Helvetica, sans-serif; font-size: 15px; line-height: 1.8; color: #1a1a1a; padding: 16px 20px; margin: 0; }
  img { max-width: 100%; height: auto; }
</style>
</head>
<body>
<%If t = "" Then%>
<p style="color:#888;">该稿件没有正文内容。</p>
<%Else%>
<%=t%>
<%End If%>
</body>
</html>
