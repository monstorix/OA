<% @language="vbscript" %>
<!--#include file="conn.asp"-->
<%
' 删除用户（管理员）：只执行删除操作
' 注：原版本在删除前查询了不存在的“单位”列（Access 遗留 schema）且读取结果未被使用，已移除
' 自我保护：不允许删除当前登录管理员自己——否则将立即失去管理中心入口，
' 若站点仅此一名管理员，系统将彻底失去管理能力
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

Dim del_id, strSql, selfId, delName, rs
del_id = Request.QueryString("del_id")
If del_id = "" Or Not IsNumeric(del_id) Then
    Response.Redirect "userlist.asp"
    Response.End
End If
del_id = CLng(del_id)

selfId = 0
If IsNumeric(Session("user_id") & "") And (Session("user_id") & "") <> "" Then selfId = CLng(Session("user_id"))

If del_id = selfId Then
    Session("flashMsg") = "不能删除自己的账号（如需注销，请由其他管理员操作）"
    Session("flashCls") = "is-warning"
Else
    ' 先取用户名用于反馈（删除后即无从读取）
    delName = ""
    Set rs = conn.Execute("SELECT username FROM oauser WHERE id=" & del_id)
    If Not rs.EOF Then delName = rs("username") & ""
    rs.Close
    Set rs = Nothing

    If delName = "" Then
        Session("flashMsg") = "该用户不存在或已被删除"
        Session("flashCls") = "is-warning"
    Else
        strSql = "DELETE FROM oauser WHERE id=" & del_id
        conn.Execute strSql
        Session("flashMsg") = "已删除用户「" & delName & "」"
        Session("flashCls") = "is-success"
    End If
End If

conn.Close
Set conn = Nothing
Response.Redirect "userlist.asp"
%>
