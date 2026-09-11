<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<%
' 稿件审稿状态快捷修改（编辑/管理员，稿件列表"通过/不通过"按钮入口）
' status：0=未审 1=通过 2=不通过
' modder 写当前登录用户ID（oauser.id）；modtime 写操作日期（yyyy-mm-dd，格式同播出时间）
If Session("jb") <> "bj" And Session("jb") <> "admin" Then
    ' 越权审稿：回稿件库并经 denied 标记触发自动消隐弹框提示
    Response.Redirect "gjgl.asp?denied=review"
    Response.End
End If

Dim id, st, strSql

' 整数安全化（非法值回退为 0）
Function SqlInt(ByVal v)
    If IsNumeric(v & "") And (v & "") <> "" Then
        SqlInt = CLng(v)
    Else
        SqlInt = 0
    End If
End Function

id = Request.QueryString("id")
If id = "" Or Not IsNumeric(id) Then
    id = 0
Else
    id = CLng(id)
End If

st = Request.QueryString("st")
If st <> "1" And st <> "2" Then st = ""

If id <> 0 And st <> "" Then
    strSql = "UPDATE doc SET status=" & st & _
             ", modder=" & SqlInt(Session("user_id")) & _
             ", modtime='" & Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2) & "'" & _
             " WHERE id=" & id
    conn.Execute strSql
End If

conn.Close
Set conn = Nothing
Response.Redirect "gjgl.asp"
%>
