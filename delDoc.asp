<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<%
' 删除稿件（编辑/管理员：gjgl.asp 列表中的删除入口对编辑和管理员显示）
If Session("jb") <> "admin" And Session("jb") <> "bj" Then
    ' 越权删除：回稿件库并经 denied 标记触发自动消隐弹框提示
    Response.Redirect "gjgl.asp?denied=del"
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
<% pageTitle = "删除稿件" %>
<meta http-equiv="refresh" content="2; url=gjgl.asp">
<!--#include file="pagehead.asp"-->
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

<!--#include file="pagefoot.asp"-->
</body>
</html>
