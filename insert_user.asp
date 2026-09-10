<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="idalloc.asp" -->
<!--#include file="Md5.inc" -->
<%
' 增加用户（仅管理员）
' 权限模型：记者-编辑-管理员 三级；部门/手机/序号等历史字段已按需求移除
If Session("jb") <> "admin" Then
    Response.Redirect "login.asp"
    Response.End
End If

' 管理中心布局标识（admin_menu.asp 高亮当前项用）
Dim adminCur
adminCur = "users"

Dim msg, user, pass1, pass2, userClass, strSql, rsChk, okInsert
msg = ""
okInsert = False

' SQL 字符串字面量安全化（\ 与 ' 均为 MySQL 转义字符，统一加倍）
Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    SqlStr = "'" & t & "'"
End Function

If Request.QueryString("doing") = "insert" Then
    user     = Trim(Request.Form("user") & "")
    pass1    = Trim(Request.Form("pass1") & "")
    pass2    = Trim(Request.Form("pass2") & "")
    userClass = Trim(Request.Form("user_class") & "")
    If userClass <> "记者" And userClass <> "编辑" And userClass <> "管理员" Then userClass = "记者"

    If user = "" Or pass1 = "" Then
        msg = "用户名和密码不能为空"
    ElseIf InStr(user, "'") > 0 Or InStr(user, "&") > 0 Then
        msg = "用户名不能包含 ' 与 & 字符"
    ElseIf pass1 <> pass2 Then
        msg = "两次输入的密码不一致"
    Else
        Set rsChk = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE 用户名=" & SqlStr(user))
        If CLng(rsChk("cnt")) > 0 Then
            msg = "该用户名已存在，请换一个"
        Else
            okInsert = True
        End If
        rsChk.Close
        Set rsChk = Nothing
    End If

    If okInsert Then
        ' ID 断层复用：显式分配最小可用ID（doc.Reporter 引用守卫防止删除用户后
        ' 其历史稿件被错挂到新用户），无空闲ID时按 MAX+1 追加。
        ' 部门/序号/手机/权限等历史字段已停用，不再产生新数据（列后续将从数据库删除）
        strSql = "INSERT INTO oauser (id, 用户类别, 用户名, 密码) VALUES (" & _
                 NextFreeId(conn, "oauser", "doc", "Reporter") & ", " & _
                 SqlStr(userClass) & ", " & SqlStr(user) & ", " & SqlStr(UCase(md5(pass1))) & ")"
        conn.Execute strSql
        Response.Redirect "userlist.asp"
        Response.End
    End If
Else
    user = ""
    userClass = "记者"
End If
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<title>用户管理 - 增加用户</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bulma@1/css/bulma.min.css" onerror="this.onerror=null;this.href='css/bulma.min.css';">
<link rel="stylesheet" href="css/site.css">
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <h1 class="title is-4">管理中心 · 增加用户</h1>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">
    <%If msg <> "" Then%>
    <div class="notification is-danger is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>
    <form method="post" action="insert_user.asp?doing=insert" class="box" style="max-width:480px;" onsubmit="showPageLoading('正在保存用户…');">
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="user">用户名</label></div>
        <div class="ufield-body"><input class="input" type="text" id="user" name="user" maxlength="20" value="<%=Server.HTMLEncode(user)%>"></div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="pass1">用户密码</label></div>
        <div class="ufield-body"><input class="input" type="password" id="pass1" name="pass1"></div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="pass2">验证密码</label></div>
        <div class="ufield-body"><input class="input" type="password" id="pass2" name="pass2"></div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="user_class">身份</label></div>
        <div class="ufield-body">
          <div class="select"><select id="user_class" name="user_class">
            <option value="记者"<%If userClass = "记者" Then%> selected<%End If%>>记者</option>
            <option value="编辑"<%If userClass = "编辑" Then%> selected<%End If%>>编辑</option>
            <option value="管理员"<%If userClass = "管理员" Then%> selected<%End If%>>管理员</option>
          </select></div>
          <p class="help mb-0">记者：上传、搜索；编辑：上传、删除、搜索；管理员：全部</p>
        </div>
      </div>
      <div class="ufield-actions">
        <a class="button is-light" href="userlist.asp">返回列表</a>
        <button class="button is-primary is-link" type="submit"><span class="icon is-small"><i data-lucide="user-plus"></i></span><span>提交</span></button>
      </div>
    </form>
      </div>
    </div>
  </div>
</section>

<footer class="footer"><div class="content has-text-centered">2026 Made With GLM and Hododo</div></footer>
</body>
</html>
