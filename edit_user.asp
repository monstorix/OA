<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="idalloc.asp" -->
<!--#include file="Md5.inc" -->
<%
' 编辑用户（仅管理员）
' 仅保留：ID 显示、用户名修改、身份变更（记者/编辑/管理员）、密码修改（留空不修改）
If Session("jb") <> "admin" Then
    Response.Redirect "login.asp"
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
Dim selfId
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
        Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE 用户名=" & SqlStr(userName) & " AND id<>" & editId)
        If CLng(rs("cnt")) > 0 Then
            msg = "该用户名已被其他用户占用"
        Else
            strSql = "UPDATE oauser SET 用户名=" & SqlStr(userName) & ", 用户类别=" & SqlStr(userClass)
            Dim newPass
            newPass = Trim(Request.Form("new_pass") & "")
            If newPass <> "" Then strSql = strSql & ", 密码=" & SqlStr(UCase(md5(newPass)))
            strSql = strSql & " WHERE id=" & editId
            conn.Execute strSql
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

' 读取当前资料
Set rs = Server.CreateObject("ADODB.RecordSet")
rs.Open "SELECT id, 用户名, 用户类别 FROM oauser WHERE id=" & editId, conn, 1, 1
If rs.EOF Then
    rs.Close
    Set rs = Nothing
    conn.Close
    Set conn = Nothing
    Response.Write "未发现指定用户"
    Response.End
End If
userName = rs("用户名") & ""
userClass = rs("用户类别") & ""
rs.Close
Set rs = Nothing
conn.Close
Set conn = Nothing

' 历史角色（总监/副总/制片人/责任编辑）不属于新三级模型，提示管理员重新设置
isLegacy = (userClass <> "记者" And userClass <> "编辑" And userClass <> "管理员")
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>用户管理 - 编辑用户</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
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
    <form method="post" action="edit_user.asp?doing=save&amp;id=<%=editId%>" class="box" style="max-width:480px;" onsubmit="showPageLoading('正在保存用户…');">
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

<footer class="footer"><div class="content has-text-centered">2026 Made With GLM and Hododo</div></footer>
</body>
</html>
