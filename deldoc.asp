<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
<%
' 删除稿件（编辑/管理员：gjgl.asp 列表中的删除入口对编辑和管理员显示）
If Session("jb") <> "admin" And Session("jb") <> "bj" Then
    ' 越权删除：回稿件库并经 denied 标记触发自动消隐弹框提示
    Response.Redirect "gjgl.asp?denied=del"
    Response.End
End If

Dim id, strSql, txDel

' ID 格式守卫：含字母等非法格式（如 1913k）或超长返回 -1，按「记录不存在」
' 跳转 notfound 页——不再静默归零跳过删除（防误判操作成功）。空参数仍为 0
' （无操作，保持原行为）。纯字符扫描实现（跨平台约束：不使用 RegExp 对象）
Function DocIdLng(ByVal s)
    Dim t, j
    t = Trim(s & "")
    DocIdLng = 0
    If t = "" Then Exit Function
    If Len(t) > 9 Then
        DocIdLng = -1
        Exit Function
    End If
    For j = 1 To Len(t)
        If InStr("0123456789", Mid(t, j, 1)) = 0 Then
            DocIdLng = -1
            Exit Function
        End If
    Next
    DocIdLng = CLng(t)
End Function

id = DocIdLng(Request.QueryString("id"))
If id = -1 Then
    conn.Close
    Set conn = Nothing
    Response.Redirect "notfound.asp?t=doc"
    Response.End
End If

If id <> 0 Then
    ' 【G3DB 迁移】五表删除入同一事务——doc 主行与四张子表（tags/reporters/
    ' revisions/locks）原子清除，中途失败整体回滚，杜绝「主行删了子表留下」
    ' 的半截状态；G3DB 不可用时回退 ADODB 逐条删除（原行为）
    If g3Ready Then
        Set txDel = g3.Begin()
        If Not IsEmpty(txDel) Then
            txDel.Exec "DELETE FROM doc WHERE id=?", id
            txDel.Exec "DELETE FROM doc_tags WHERE doc_id=?", id
            txDel.Exec "DELETE FROM doc_reporters WHERE doc_id=?", id
            txDel.Exec "DELETE FROM doc_revisions WHERE doc_id=?", id
            txDel.Exec "DELETE FROM doc_edit_locks WHERE doc_id=?", id
            If Err.Number <> 0 Then
                Err.Clear
                txDel.Rollback
            Else
                txDel.Commit
            End If
            Set txDel = Nothing
        End If
        If Err.Number <> 0 Then Err.Clear
    Else
        strSql = "DELETE FROM doc WHERE id=" & id
        conn.Execute strSql
        ' 同步清理子表遗留（子表数据与新稿严格隔离——doc.id 删除后断层会被
        ' NextFreeId 自愈复用，遗留行会被继承 ID 的新稿看到）：
        '   doc_tags / doc_reporters 对 doc 外键为 ON DELETE CASCADE，显式清理双保险；
        '   doc_revisions / doc_edit_locks 无外键约束，必须显式删——否则新稿会看到
        '   旧稿的修改记录、或心跳窗口内误显示「正在编辑」横幅。
        '   （docjl 旧文档日志表已从数据库移除，不再清理）
        conn.Execute "DELETE FROM doc_tags WHERE doc_id=" & id
        conn.Execute "DELETE FROM doc_reporters WHERE doc_id=" & id
        conn.Execute "DELETE FROM doc_revisions WHERE doc_id=" & id
        conn.Execute "DELETE FROM doc_edit_locks WHERE doc_id=" & id
    End If
End If

If g3Ready Then
    g3.Close
    Set g3 = Nothing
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
