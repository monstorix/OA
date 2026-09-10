<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="md5.inc" -->
<%
' myinfo.asp — 个人信息（全站用户自助页）：修改自己的用户名与密码
' 互操作安全性约定：
'   1. 仅能改动自己——更新与查重 SQL 一律以会话中的 user_id（登录时写入，
'      不可经表单伪造）为唯一目标，绝不接受任何传入的 id；
'   2. 任何修改（含仅改用户名）都必须先验证当前登录密码，防止会话被
'      劫持/离开工位时账号资料被冒改；
'   3. 校验规则与管理员端 edit_user.asp/insert_user.asp 完全一致
'      （非空、≤20 字、不得含 ' 与 &、全站唯一），管理员仍可在
'      用户管理中维护全部用户的用户名、密码与身份。
If Session("jb") = "" Then
    Response.Redirect "login.asp"
    Response.End
End If

Dim uid, strSql, rs, msg, msgCls
Dim userName, userClass, oldPass, newPass, newPass2, saveOk, newName
msg = ""
msgCls = "is-success"

uid = Session("user_id") & ""
If uid = "" Or Not IsNumeric(uid) Then
    Response.Redirect "login.asp"
    Response.End
End If
uid = CLng(uid)

' SQL 字符串字面量安全化（与 edit_user.asp 一致：\ 与 ' 均加倍）
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = "'" & t & "'"
End Function

saveOk = False
If Request.QueryString("doing") = "save" Then
    oldPass = Trim(Request.Form("old_pass") & "")
    newName = Trim(Request.Form("user_name") & "")
    newPass = Trim(Request.Form("new_pass") & "")
    newPass2 = Trim(Request.Form("new_pass2") & "")

    If newName = "" Then
        msg = "用户名不能为空"
        msgCls = "is-danger"
    ElseIf Len(newName) > 20 Then
        msg = "用户名不能超过 20 字"
        msgCls = "is-danger"
    ElseIf InStr(newName, "'") > 0 Or InStr(newName, "&") > 0 Then
        msg = "用户名不能包含 ' 与 & 字符"
        msgCls = "is-danger"
    ElseIf oldPass = "" Then
        msg = "请输入当前登录密码以确认身份"
        msgCls = "is-danger"
    Else
        ' 验证当前密码（存储值为 UCase(MD5(密码))，与登录端一致）
        Set rs = conn.Execute("SELECT 密码 FROM oauser WHERE id=" & uid)
        If rs.EOF Then
            msg = "会话已失效，请重新登录后再试"
            msgCls = "is-danger"
        ElseIf UCase(md5(oldPass)) <> UCase(rs("密码") & "") Then
            msg = "当前登录密码不正确"
            msgCls = "is-danger"
        Else
            saveOk = True
        End If
        rs.Close
        Set rs = Nothing
    End If

    If saveOk And newPass <> "" And newPass <> newPass2 Then
        msg = "两次输入的新密码不一致"
        msgCls = "is-danger"
        saveOk = False
    End If

    If saveOk Then
        ' 用户名全站唯一（排除自己；数据库唯一索引兜底）
        Set rs = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE 用户名=" & SqlStr(newName) & " AND id<>" & uid)
        If CLng(rs("cnt")) > 0 Then
            msg = "该用户名已被其他用户占用"
            msgCls = "is-danger"
            saveOk = False
        End If
        rs.Close
        Set rs = Nothing
    End If

    If saveOk Then
        strSql = "UPDATE oauser SET 用户名=" & SqlStr(newName)
        If newPass <> "" Then strSql = strSql & ", 密码=" & SqlStr(UCase(md5(newPass)))
        strSql = strSql & " WHERE id=" & uid
        conn.Execute strSql
        ' 同步会话与登录 Cookie，避免显示旧名/下次登录 prefilled 旧名
        Session("user") = newName
        Response.Cookies("ryuser") = newName
        Response.Cookies("ryuser").Expires = Date + 360
        userName = newName
        msg = "保存成功"
    End If
Else
    newName = ""
End If

' 读取当前资料（表单回显：保存成功后回显新名；失败时回显所提交名）
Set rs = Server.CreateObject("ADODB.RecordSet")
rs.Open "SELECT id, 用户名, 用户类别 FROM oauser WHERE id=" & uid, conn, 1, 1
If rs.EOF Then
    rs.Close
    Set rs = Nothing
    conn.Close
    Set conn = Nothing
    Response.Redirect "login.asp"
    Response.End
End If
If newName = "" Then newName = rs("用户名") & ""
userName = rs("用户名") & ""
userClass = rs("用户类别") & ""
rs.Close
Set rs = Nothing
conn.Close
Set conn = Nothing
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>个人信息</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <h1 class="title is-4">个人信息</h1>
    <%If msg <> "" Then%>
    <div class="notification <%=msgCls%> is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>
    <form method="post" action="myinfo.asp?doing=save" class="box" style="max-width:480px;" onsubmit="showPageLoading('正在保存…');">
      <div class="ufield">
        <div class="ufield-label"><label class="label">用户 ID</label></div>
        <div class="ufield-body">
          <span class="tag is-light is-medium"><%=uid%></span>
          <p class="help mb-0">ID 由数据库统一分配，不可自行修改。</p>
        </div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="user_class">身份</label></div>
        <div class="ufield-body">
          <span class="tag <%If userClass = "管理员" Then%>is-danger<%ElseIf userClass = "编辑" Then%>is-success<%Else%>is-info<%End If%> is-medium"><%=Server.HTMLEncode(userClass)%></span>
          <p class="help mb-0">身份由管理员分配，如需变更请联系管理员。</p>
        </div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="user_name">用户名</label></div>
        <div class="ufield-body"><input class="input" type="text" id="user_name" name="user_name" maxlength="20" value="<%=Server.HTMLEncode(newName)%>"></div>
      </div>
      <hr class="my-3">
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="old_pass">当前密码</label></div>
        <div class="ufield-body"><input class="input" type="password" id="old_pass" name="old_pass" autocomplete="current-password" placeholder="修改任何信息都需先验证当前密码"></div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="new_pass">新密码</label></div>
        <div class="ufield-body"><input class="input" type="password" id="new_pass" name="new_pass" autocomplete="new-password" placeholder="留空则不修改密码"></div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="new_pass2">确认新密码</label></div>
        <div class="ufield-body"><input class="input" type="password" id="new_pass2" name="new_pass2" autocomplete="new-password" placeholder="再次输入新密码"></div>
      </div>
      <div class="ufield-actions">
        <button class="button is-primary is-link" type="submit">
          <span class="icon is-small"><i data-lucide="save"></i></span><span>保存</span>
        </button>
      </div>
    </form>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 Made With GLM and Hododo</div></footer>
</body>
</html>
