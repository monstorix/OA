<% @language="vbscript" %>
<% adodbLazy = True %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp"-->
<!--#include file="idalloc.asp" -->
<!--#include file="Md5.inc" -->
<%
' 增加用户（仅管理员）
' 权限模型：记者-编辑-管理员 三级；部门/手机/序号等历史字段已按需求移除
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
        ' 【G3DB 迁移】查重走 G3DB 参数化（失败回退 ADODB）
        Set rsChk = Nothing
        If g3Ready Then
            Set rsChk = g3.Query("SELECT COUNT(*) AS cnt FROM oauser WHERE username=?", user)
        End If
        ' Not g3Ready 前置：g3Ready=False 时 rsChk 为 Nothing 而 IsEmpty(Nothing)=False（探针实证）
        If Not g3Ready Or IsEmpty(rsChk) Then
            EnsureConn
            Set rsChk = conn.Execute("SELECT COUNT(*) AS cnt FROM oauser WHERE username=" & SqlStr(user))
        End If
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
        ' 【CONN_MODE off】ID 分配双路：G3DB 优先（NextFreeIdG3 失败静默返回 0，
        ' INSERT id=0 触发自增兜底），不可用时回退 ADODB conn——与 INSERT 本体
        ' 的 g3 优先/ADODB 回退同分支口径
        Dim nextUid, insOk, rsV
        If g3Ready Then
            nextUid = NextFreeIdG3(g3, "oauser", "doc", "Reporter")
        Else
            nextUid = NextFreeId(conn, "oauser", "doc", "Reporter")
        End If
        insOk = False
        If g3Ready Then
            g3.Exec "INSERT INTO oauser (id, urole, username, password) VALUES (?, ?, ?, ?)", nextUid, userClass, user, UCase(md5(pass1))
            If Err.Number = 0 Then
                ' g3.Exec 失败静默（2026-09-24 探针实证）：回查确认落库，
                ' 未确认则走 ADODB 回退（其 Err 语义可靠）
                Set rsV = g3.Query("SELECT id FROM oauser WHERE id=?", nextUid)
                If Not IsEmpty(rsV) Then
                    If Not rsV.EOF Then insOk = True
                    rsV.Close
                End If
                Set rsV = Nothing
            Else
                Err.Clear
            End If
        End If
        If Not insOk Then
            strSql = "INSERT INTO oauser (id, urole, username, password) VALUES (" & _
                     nextUid & ", " & _
                     SqlStr(userClass) & ", " & SqlStr(user) & ", " & SqlStr(UCase(md5(pass1))) & ")"
            EnsureConn
            conn.Execute strSql
        End If
        If g3Ready Then
            g3.Close
            Set g3 = Nothing
        End If
        CloseConn
        Set conn = Nothing
        Response.Redirect "userlist.asp"
        Response.End
    End If
Else
    user = ""
    userClass = "记者"
End If

If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
CloseConn
Set conn = Nothing
%>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "管理中心 - 增加用户" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-fluid">
    <h1 class="title is-4">管理中心 · 增加用户</h1>
    <div class="columns">
      <aside class="column is-2-desktop is-3-tablet">
        <!--#include file="admin_menu.asp"-->
      </aside>
      <div class="column">
    <%If msg <> "" Then%>
    <div class="notification is-danger is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>
    <form method="post" action="insert_user.asp?doing=insert" class="box box-narrow" onsubmit="showPageLoading('正在保存用户…');">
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

<!--#include file="pagefoot.asp"-->
</body>
</html>
