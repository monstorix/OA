<% adodbLazy = True %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp"-->
<%
' 退出登录：复位在线标记（sflk）并销毁会话，返回登录页
Dim userId
userId = Session("user_id") & ""
If userId <> "" And IsNumeric(userId) Then
    ' 【G3DB 迁移】参数化 UPDATE，失败回退 ADODB 原拼接
    Dim lkOk
    lkOk = False
    If g3Ready Then
        g3.Exec "UPDATE oauser SET sflk=0 WHERE id=?", CLng(userId)
        If Err.Number = 0 Then
            lkOk = True
        Else
            Err.Clear
        End If
    End If
    If Not lkOk And adodbMode <> "off" Then
        ' off 模式跳过 ADODB 兜底（stub 必抛 Err 5 → 登出 500；off 下 sflk 在线
        ' 标记由下次登录复位，不影响会话销毁本身）
        EnsureConn
        conn.Execute "UPDATE oauser SET sflk=0 WHERE id=" & CLng(userId)
    End If
End If
If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
Session.Abandon
Response.Redirect "login.asp"
Response.End
%>
