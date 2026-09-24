<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp"-->
<!--#include file="Md5.inc"-->
<%
' 注意：conn.asp 中已声明 Option Explicit（页面级生效），本页所有变量均须先 Dim
' 【CONN_MODE】本页不 opt-in 惰性打开：登录无条件需要数据库（凭证查询 +
' connReady 安装引导门），lazy 无收益
Dim name, pass, user, okLogin, m, strSql, rs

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
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    CloseConn
    Set conn = Nothing
    Response.Redirect "login.asp?err=2"
    Response.End
End If
If pass = "" Then
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    CloseConn
    Set conn = Nothing
    Response.Redirect "login.asp?err=3"
    Response.End
End If

user = name

' 过滤用户名中的特殊字符（沿用原有防注入规则；G3DB 路径已参数化，此处仅纵深防御）
m = 0
If InStr(user, "'") <> 0 Then m = 9
If InStr(user, "&") <> 0 Then m = 9

If user <> "" And m <> 9 Then
    ' 【G3DB 迁移】凭证查询参数化（G3DB 优先，失败回退 ADODB 原路径）。
    ' 【bcrypt 渐进升级】存储口径有两种（legacy UCase(MD5) / $2 bcrypt），
    ' 哈希等值不能下推 WHERE——仅按用户名取行，PwVerify 代码内分流比对。
    If g3Ready Then
        Set rs = g3.Query("SELECT * FROM oauser WHERE username=?", user)
    End If
    If IsEmpty(rs) Then
        strSql = "SELECT * FROM oauser WHERE username='" & user & "'"
        Set rs = Server.CreateObject("ADODB.Recordset")
        EnsureConn
        rs.Open strSql, conn, 1, 3
    End If
    okLogin = False
    If Not rs.EOF Then
        If PwVerify(Trim(pass), rs("password") & "") Then okLogin = True
    End If
    If okLogin Then
        ' 权限等级简化为三级：记者(jz)-编辑(bj)-管理员(admin)
        ' 历史角色（总监/副总/制片人/责任编辑）统一降级为编辑；
        ' 管理员可在用户管理中将其身份改为三级之一（保存即完成数据迁移）
        Select Case rs("urole") & ""
            Case "记者"   : Session("jb") = "jz"
            Case "编辑"   : Session("jb") = "bj"
            Case "管理员" : Session("jb") = "admin"
            Case "总监", "副总", "制片人", "责任编辑" : Session("jb") = "bj"
            Case Else    : Session("jb") = "jz"
        End Select
        Session("user_id")  = rs("id")
        Session("user_lb")  = rs("urole")
        Session("user")     = user
        ' 部门/部门编号/权限/序号等历史字段已停用，不再写入会话（列后续将从数据库删除）
        Session("classid")  = 2

        Response.Cookies("ryuser") = user
        Response.Cookies("ryuser").Expires = Date + 360

        ' 在线标记：G3DB 参数化 UPDATE；ADODB 回退保持游标行更新
        If g3Ready Then
            g3.Exec "UPDATE oauser SET sflk=1 WHERE id=?", CLng(rs("id") & "")
            If Err.Number <> 0 Then Err.Clear
        Else
            rs("sflk") = True
            rs.Update
        End If
        ' 【bcrypt 渐进升级】legacy MD5 命中 → 原地重哈希升级存储
        ' （PwHash 内部自检 G3Crypto 可用性，不可用时返回 legacy 口径等效改写；
        '   g3 不可用时跳过，下次成功登录再升级；升级失败静默无害）
        If g3Ready And Left(rs("password") & "", 2) <> "$2" Then
            g3.Exec "UPDATE oauser SET password=? WHERE id=?", PwHash(Trim(pass)), CLng(rs("id") & "")
            If Err.Number <> 0 Then Err.Clear
        End If
    Else
        ' 凭证错误：回登录页以服务端横幅提示（err=1），不再用原生 alert 中转页
        rs.Close
        Set rs = Nothing
        If g3Ready Then
            g3.Close
            Set g3 = Nothing
        End If
        CloseConn
        Set conn = Nothing
        Response.Redirect "login.asp?err=1"
        Response.End
    End If
    rs.Close
    Set rs = Nothing
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    CloseConn
    Set conn = Nothing
End If

' 登录成功：直接重定向系统首页（加载反馈由登录页的页面遮罩承担，
' 不再输出旧的"正在加载请稍后"中转页）
Response.Redirect "guanli.asp"
Response.End
%>
