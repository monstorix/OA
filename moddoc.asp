<% @language="vbscript" %>
<!--#include file="./conn.asp"-->
<!--#include file="./g3conn.asp"-->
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

' ID 格式守卫：含字母等非法格式（如 1913k）或超长返回 -1，按「记录不存在」
' 跳转 notfound 页——不再静默归零跳过审稿（防误判操作成功）。空参数仍为 0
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

st = Request.QueryString("st")
If st <> "1" And st <> "2" Then st = ""

If id <> 0 And st <> "" Then
    ' 【G3DB 迁移】审稿状态更新参数化（st 已白名单、id 已格式守卫，参数化为
    ' 纵深防御）；G3DB 不可用回退 ADODB 拼接（原行为）
    If g3Ready Then
        ' 参数按位置逐一传（G3DB 变长参数为位置绑定，勿包 Array——数组会被
        ' 当作单一参数）
        g3.Exec "UPDATE doc SET status=?, modder=?, modtime=? WHERE id=?", st, SqlInt(Session("user_id")), Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2), id
        If Err.Number <> 0 Then Err.Clear
    Else
        strSql = "UPDATE doc SET status=" & st & _
                 ", modder=" & SqlInt(Session("user_id")) & _
                 ", modtime='" & Year(Now()) & "-" & Right("0" & Month(Now()), 2) & "-" & Right("0" & Day(Now()), 2) & "'" & _
                 " WHERE id=" & id
        conn.Execute strSql
    End If
End If

If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing
Response.Redirect "gjgl.asp"
%>
