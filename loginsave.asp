<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="Md5.inc"-->
<%
' 注意：conn.asp 中已声明 Option Explicit（页面级生效），本页所有变量均须先 Dim
Dim name, pass, user, password, m, strSql, rs

Response.Buffer = True
Response.Expires = 0

' 数据库未就绪（未安装/连接失败）时引导至安装向导，避免报错
If Not connReady Then
    Response.Redirect "install.asp"
    Response.End
End If

name = Trim(Request.Form("name"))
pass = Request.Form("pass")

If name = "" Then
    ShowError "你的用户名没有填写"
    Response.End
End If
If pass = "" Then
    ShowError "你的密码没有填写"
    Response.End
End If

user = name
password = UCase(md5(Trim(pass)))

' 过滤用户名中的特殊字符（沿用原有防注入规则）
m = 0
If InStr(user, "'") <> 0 Then m = 9
If InStr(user, "&") <> 0 Then m = 9

If user <> "" And password <> "" And m <> 9 Then
    strSql = "SELECT * FROM oauser WHERE 用户名='" & user & "' AND 密码='" & password & "'"
    Set rs = Server.CreateObject("ADODB.Recordset")
    rs.Open strSql, conn, 1, 3
    If Not rs.EOF Then
        ' 权限等级简化为三级：记者(jz)-编辑(bj)-管理员(admin)
        ' 历史角色（总监/副总/制片人/责任编辑）统一降级为编辑；
        ' 管理员可在用户管理中将其身份改为三级之一（保存即完成数据迁移）
        Select Case rs("用户类别") & ""
            Case "记者"   : Session("jb") = "jz"
            Case "编辑"   : Session("jb") = "bj"
            Case "管理员" : Session("jb") = "admin"
            Case "总监", "副总", "制片人", "责任编辑" : Session("jb") = "bj"
            Case Else    : Session("jb") = "jz"
        End Select
        Session("user_id")  = rs("id")
        Session("user_lb")  = rs("用户类别")
        Session("user")     = user
        ' 部门/部门编号/权限/序号等历史字段已停用，不再写入会话（列后续将从数据库删除）
        Session("classid")  = 2

        Response.Cookies("ryuser") = user
        Response.Cookies("ryuser").Expires = Date + 360

        rs("sflk") = True
        rs.Update
    Else
        ' 凭证错误：先释放记录集与连接再输出提示（Response.End 前不清理会滞留至请求回收）
        rs.Close
        Set rs = Nothing
        conn.Close
        Set conn = Nothing
        Response.Write "<!DOCTYPE html>" & vbCrLf & _
            "<html lang=""zh-CN""><head><meta charset=""utf-8""><title>登录失败</title></head>" & vbCrLf & _
            "<body><script>alert('用户名或者密码错误！');top.location='login.asp';</script></body></html>"
        Response.End
    End If
    rs.Close
    Set rs = Nothing
    conn.Close
    Set conn = Nothing
End If

' 登录成功：直接重定向系统首页（加载反馈由登录页的页面遮罩承担，
' 不再输出旧的"正在加载请稍后"中转页）
Response.Redirect "guanli.asp"
Response.End
%>
<%
' 输出 HTML5 错误提示页
Sub ShowError(msg)
    Response.Write "<!DOCTYPE html>" & vbCrLf & _
        "<html lang=""zh-CN""><head><meta charset=""utf-8""><title>登录提示</title></head>" & vbCrLf & _
        "<body style=""text-align:center;font-family:'Microsoft YaHei',sans-serif;"">" & vbCrLf & _
        "<p><strong>SORRY</strong></p>" & vbCrLf & _
        "<p>" & Server.HTMLEncode(msg) & "</p>" & vbCrLf & _
        "<p><a href=""javascript:history.back();"">回去重来</a></p>" & vbCrLf & _
        "</body></html>"
End Sub
%>
