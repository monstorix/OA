<% @language="vbscript" %>
<% adodbLazy = True %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp"-->
<!--#include file="idalloc.asp" -->
<!--#include file="Md5.inc" -->
<%
' 编辑用户（仅管理员）
' 仅保留：ID 显示、用户名修改、身份变更（记者/编辑/管理员）、密码修改（留空不修改）
If Session("jb") = "" Then
    Response.Redirect "login.asp?exp=1"
    Response.End
End If
If Session("jb") <> "admin" Then
    Response.Redirect "gjgl.asp?denied=area"
    Response.End
End If

' 管理中心布局标识（admin_menu.asp 高亮当前项用）
Dim adminCur
adminCur = "users"

' 禁止浏览器缓存本页（动态表单页），避免布局/功能更新后仍展示旧版本
Response.CacheControl = "no-cache"
Response.AddHeader "Pragma", "no-cache"
Response.Expires = -1

Dim editId, strSql, rs, msg
Dim userName, userClass, isLegacy
Dim selfId, newPass
msg = ""

' 当前登录管理员自身 ID（自我保护判定用；会话值登录时写入，仅数字）
selfId = 0
If IsNumeric(Session("user_id") & "") And (Session("user_id") & "") <> "" Then selfId = CLng(Session("user_id"))

' SQL 字符串字面量安全化（\ 与 ' 均为 MySQL 转义字符，统一加倍）
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = "'" & t & "'"
End Function

editId = Request.QueryString("id")
If editId = "" Or Not IsNumeric(editId) Then
    Response.Redirect "userlist.asp"
    Response.End
Else
    editId = CLng(editId)
End If

If Request.QueryString("doing") = "save" Then
    userName  = Trim(Request.Form("user_name") & "")
    userClass = Trim(Request.Form("user_class") & "")
    If userClass <> "记者" And userClass <> "编辑" And userClass <> "管理员" Then userClass = "记者"

    If userName = "" Then
        msg = "用户名不能为空"
    ElseIf InStr(userName, "'") > 0 Or InStr(userName, "&") > 0 Then
        msg = "用户名不能包含 ' 与 & 字符"
    ElseIf editId = selfId And userClass <> "管理员" Then
        ' 自我保护：把当前登录管理员自己改为非管理员会立即失去管理中心入口，
        ' 若站点仅此一名管理员，系统将彻底失去管理能力——后端强制拦截
        msg = "不能修改自己的身份（如需变更，请由其他管理员操作）"
    Else
        ' 【G3DB 迁移】查重/更新走 G3DB 参数化（失败回退 ADODB 原拼接路径）
        Set rs = Nothing
        If g3Ready Then
            Set rs = g3.Query("SELECT COUNT(*) AS cnt FROM oauser WHERE username=? AND id<>?", userName, editId)
        End If
        ' Not g3Ready 前置：g3Ready=False 时 rs 为 Nothing 而 IsEmpty(Nothing)=False（探针实证）
        If Not g3Ready Or IsEmpty(rs) Then
            EnsureConn
            Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE username=" & SqlStr(userName) & " AND id<>" & editId)
        End If
        If CLng(rs("cnt")) > 0 Then
            msg = "该用户名已被其他用户占用"
        Else
            Dim execOk, rsV
            execOk = False
            If g3Ready Then
                newPass = Trim(Request.Form("new_pass") & "")
                If newPass <> "" Then
                    g3.Exec "UPDATE oauser SET username=?, urole=?, password=? WHERE id=?", userName, userClass, UCase(md5(newPass)), editId
                Else
                    g3.Exec "UPDATE oauser SET username=?, urole=? WHERE id=?", userName, userClass, editId
                End If
                If Err.Number = 0 Then
                    ' g3.Exec 失败静默（2026-09-24 探针实证：唯一键冲突不抛 Err），
                    ' 回查确认生效，未确认则走下方 ADODB 回退（其 Err 语义可靠）
                    Set rsV = g3.Query("SELECT id FROM oauser WHERE id=? AND username=?", editId, userName)
                    If Not IsEmpty(rsV) Then
                        If Not rsV.EOF Then execOk = True
                        rsV.Close
                    End If
                    Set rsV = Nothing
                Else
                    Err.Clear
                End If
            End If
            If Not execOk Then
                strSql = "UPDATE oauser SET username=" & SqlStr(userName) & ", urole=" & SqlStr(userClass)
                newPass = Trim(Request.Form("new_pass") & "")
                If newPass <> "" Then strSql = strSql & ", password=" & SqlStr(UCase(md5(newPass)))
                strSql = strSql & " WHERE id=" & editId
                EnsureConn
                conn.Execute strSql
            End If
            ' 改了自己的用户名则同步会话与 Cookie（与 myinfo.asp 口径一致）
            If editId = selfId And userName <> Session("user") & "" Then
                Session("user") = userName
                Response.Cookies("ryuser") = userName
                Response.Cookies("ryuser").Expires = Date + 360
            End If
            msg = "保存成功"
        End If
        rs.Close
        Set rs = Nothing
    End If
End If

' 读取当前资料（【G3DB 迁移】开语句分叉，读循环形状两路一致）
Set rs = Nothing
If g3Ready Then
    Set rs = g3.Query("SELECT id, username, urole FROM oauser WHERE id=?", editId)
End If
' Not g3Ready 前置：g3Ready=False 时 rs 为 Nothing 而 IsEmpty(Nothing)=False（探针实证）
If Not g3Ready Or IsEmpty(rs) Then
    Set rs = Server.CreateObject("ADODB.RecordSet")
    EnsureConn
    rs.Open "SELECT id, username, urole FROM oauser WHERE id=" & editId, conn, 1, 1
End If
If rs.EOF Then
    ' 记录不存在：统一跳转提示页（不再裸文本输出到空白页）
    rs.Close
    Set rs = Nothing
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    CloseConn
    Set conn = Nothing
    Response.Redirect "notfound.asp?t=user"
    Response.End
End If
userName = rs("username") & ""
userClass = rs("urole") & ""
rs.Close
Set rs = Nothing
If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
CloseConn
Set conn = Nothing

' 历史角色（总监/副总/制片人/责任编辑）不属于新三级模型，提示管理员重新设置
isLegacy = (userClass <> "记者" And userClass <> "编辑" And userClass <> "管理员")
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "管理中心 - 编辑用户" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">管理中心 · 编辑用户</h1>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">
    <%If isLegacy Then%>
    <div class="notification is-warning is-light py-2">当前身份“<%=Server.HTMLEncode(userClass)%>”属于历史角色，保存后将转为下面选择的三级身份。</div>
    <%End If%>
    <%If msg <> "" Then%>
    <div class="notification <%If msg = "保存成功" Then%>is-success<%Else%>is-danger<%End If%> is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>
    <form method="post" action="edit_user.asp?doing=save&amp;id=<%=editId%>" class="box box-narrow" onsubmit="showPageLoading('正在保存用户…');">
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="user_id">用户 ID</label></div>
        <div class="ufield-body"><input class="input" type="text" id="user_id" value="<%=editId%>" readonly></div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="user_name">用户名</label></div>
        <div class="ufield-body"><input class="input" type="text" id="user_name" name="user_name" maxlength="20" value="<%=Server.HTMLEncode(userName)%>"></div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="user_class">身份</label></div>
        <div class="ufield-body">
          <div class="select"><select id="user_class" name="user_class"<%If editId = selfId Then%> disabled<%End If%>>
            <option value="记者"<%If userClass = "记者" Then%> selected<%End If%>>记者</option>
            <option value="编辑"<%If userClass = "编辑" Then%> selected<%End If%>>编辑</option>
            <option value="管理员"<%If userClass = "管理员" Then%> selected<%End If%>>管理员</option>
          </select></div>
          <%If editId = selfId Then%>
          <input type="hidden" name="user_class" value="管理员">
          <p class="help mb-0">这是您自己的账号：身份不可自行变更（保持「管理员」），如需变更请由其他管理员操作。</p>
          <%End If%>
        </div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="new_pass">新密码</label></div>
        <div class="ufield-body"><input class="input" type="password" id="new_pass" name="new_pass" placeholder="留空则不修改密码"></div>
      </div>
      <div class="ufield-actions">
        <a class="button is-light" href="userlist.asp">返回列表</a>
        <button class="button is-primary is-link" type="submit"><span class="icon is-small"><i data-lucide="save"></i></span><span>保存</span></button>
      </div>
    </form>
      </div>
    </div>
  </div>
</section>

<!--#include file="pagefoot.asp"-->
</body>
</html>
