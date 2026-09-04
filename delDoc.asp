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
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>正在进入管理页面</title>
<meta http-equiv="refresh" content="2; url=gjgl.asp">
<style>
body {
  margin: 0;
  padding-top: 40px;
  text-align: center;
  color: #000;
  font-family: "Microsoft YaHei", SimSun, sans-serif;
  font-size: 10.5pt;
}
</style>
</head>
<body>
<p>删除成功！系统自动返回管理页面。</p>
<footer style="padding:10px;text-align:center;font-size:9pt;color:#888;">2026 融媒体中心</footer>
</body>
</html>
