<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<%
' 删除稿件（编辑/管理员：gjgl.asp 列表中的删除入口对编辑和管理员显示）
If Session("jb") <> "admin" And Session("jb") <> "bj" Then
    Response.Redirect "gjgl.asp"
    Response.End
End If

Dim id, strSql

id = Request.QueryString("id")
If id = "" Or Not IsNumeric(id) Then
    id = 0
Else
    id = CLng(id)
End If

If id <> 0 Then
    strSql = "DELETE FROM doc WHERE id=" & id
    conn.Execute strSql
    ' 同步清理标签关联（doc_tags 对 doc 外键为 ON DELETE CASCADE，此处显式清理双保险；
    ' 旧文档日志表 docjl 已从数据库移除，不再清理）
    conn.Execute "DELETE FROM doc_tags WHERE doc_id=" & id
End If

conn.Close
Set conn = Nothing
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>删除稿件</title>
<meta http-equiv="refresh" content="2; url=gjgl.asp">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <div class="message is-success">
      <div class="message-header">删除成功</div>
      <div class="message-body">稿件已删除，系统自动返回稿件列表。</div>
    </div>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 Made With GLM and Hododo</div></footer>
</body>
</html>
