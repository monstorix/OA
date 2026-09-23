<% @language="vbscript" %>
<% adodbLazy = True %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp"-->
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
    Response.Redirect "login.asp?exp=1"
    Response.End
End If

Dim uid, strSql, rs, msg, msgCls
Dim userName, userClass, oldPass, newPass, newPass2, saveOk, newName
Dim sqPass, sqQ, sqQCustom, sqA, sqSet, sqQCur, sqPresets, sqP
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

' 密保答案归一化（与 register/findpass 设置与比对口径一致）：
' 转小写 + 去首尾空格 + 去全部半/全角空格
Function NormAnswer(ByVal s)
    Dim t
    t = LCase(Trim(s & ""))
    t = Replace(t, " ", "")
    t = Replace(t, "　", "")
    NormAnswer = t
End Function

' 【G3DB 迁移】字面 SQL 只读查询统一经 Q()：G3DB 优先，失败回退 ADODB
' （SQL 文本两路完全一致；目标 id 一律取自会话 uid，无注入面）
Function Q(ByVal sql)
    Dim r
    Set r = Nothing
    If g3Ready Then Set r = g3.Query(sql)
    If Not g3Ready Or IsEmpty(r) Then
        EnsureConn
        Set r = conn.Execute(sql)
    End If
    Set Q = r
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
        Set rs = Q("SELECT password FROM oauser WHERE id=" & uid)
        If rs.EOF Then
            msg = "会话已失效，请重新登录后再试"
            msgCls = "is-danger"
        ElseIf UCase(md5(oldPass)) <> UCase(rs("password") & "") Then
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
        Set rs = Q("SELECT COUNT(*) AS cnt FROM oauser WHERE username=" & SqlStr(newName) & " AND id<>" & uid)
        If CLng(rs("cnt")) > 0 Then
            msg = "该用户名已被其他用户占用"
            msgCls = "is-danger"
            saveOk = False
        End If
        rs.Close
        Set rs = Nothing
    End If

    If saveOk Then
        ' 【G3DB 迁移】资料更新参数化（留空新密码则不改密），失败回退 ADODB 原拼接
        Dim miOk, rsV
        miOk = False
        If g3Ready Then
            If newPass <> "" Then
                g3.Exec "UPDATE oauser SET username=?, password=? WHERE id=?", newName, UCase(md5(newPass)), uid
            Else
                g3.Exec "UPDATE oauser SET username=? WHERE id=?", newName, uid
            End If
            If Err.Number = 0 Then
                ' g3.Exec 失败静默（2026-09-24 探针实证）：回查确认生效，
                ' 未确认则走 ADODB 回退（重名唯一索引竞态由其 Err 兜底）
                Set rsV = g3.Query("SELECT id FROM oauser WHERE id=? AND username=?", uid, newName)
                If Not IsEmpty(rsV) Then
                    If Not rsV.EOF Then miOk = True
                    rsV.Close
                End If
                Set rsV = Nothing
            Else
                Err.Clear
            End If
        End If
        If Not miOk Then
            strSql = "UPDATE oauser SET username=" & SqlStr(newName)
            If newPass <> "" Then strSql = strSql & ", password=" & SqlStr(UCase(md5(newPass)))
            strSql = strSql & " WHERE id=" & uid
            EnsureConn
            conn.Execute strSql
        End If
        ' 同步会话与登录 Cookie，避免显示旧名/下次登录 prefilled 旧名
        Session("user") = newName
        Response.Cookies("ryuser") = newName
        Response.Cookies("ryuser").Expires = Date + 360
        userName = newName
        msg = "保存成功"
    End If
ElseIf Request.QueryString("doing") = "sq" Then
    ' —— 密保设置：同样必须先验证当前密码（与本页安全模型一致）——
    ' 问题+答案成对写入；答案仅存 UCase(MD5(NormAnswer(答案)))，绝不明文落库；
    ' 已设置时可随时重设（以当前密码为身份凭据，无需旧答案）
    newName = ""
    sqPass = Request.Form("sq_pass") & ""
    sqQ = Trim(Request.Form("sq_q") & "")
    sqQCustom = Trim(Request.Form("sq_q_custom") & "")
    sqA = Trim(Request.Form("sq_a") & "")
    If sqQ = "custom" Then sqQ = sqQCustom
    If sqPass = "" Then
        msg = "请输入当前登录密码以确认身份"
        msgCls = "is-danger"
    ElseIf sqQ = "" Or sqA = "" Then
        msg = "密保问题与答案均需填写"
        msgCls = "is-danger"
    ElseIf Len(sqQ) < 2 Or Len(sqQ) > 50 Then
        msg = "密保问题须为 2-50 字"
        msgCls = "is-danger"
    Else
        Set rs = Q("SELECT password FROM oauser WHERE id=" & uid)
        If rs.EOF Then
            msg = "会话已失效，请重新登录后再试"
            msgCls = "is-danger"
        ElseIf UCase(md5(sqPass)) <> UCase(rs("password") & "") Then
            msg = "当前登录密码不正确"
            msgCls = "is-danger"
        Else
            ' 【G3DB 迁移】密保写入参数化，失败回退 ADODB 原拼接
            Dim sqOk
            sqOk = False
            If g3Ready Then
                g3.Exec "UPDATE oauser SET sec_q=?, sec_a=? WHERE id=?", sqQ, UCase(md5(NormAnswer(sqA))), uid
                If Err.Number = 0 Then
                    sqOk = True
                Else
                    Err.Clear
                End If
            End If
            If Not sqOk Then
                EnsureConn
                conn.Execute "UPDATE oauser SET sec_q=" & SqlStr(sqQ) & _
                             ", sec_a=" & SqlStr(UCase(md5(NormAnswer(sqA)))) & _
                             " WHERE id=" & uid
            End If
            msg = "密保问题已保存：忘记密码时可在登录页自助找回"
        End If
        rs.Close
        Set rs = Nothing
    End If
Else
    newName = ""
End If

' 读取当前资料（表单回显：保存成功后回显新名；失败时回显所提交名）
Set rs = Q("SELECT id, username, urole, sec_q, sec_a FROM oauser WHERE id=" & uid)
If rs.EOF Then
    rs.Close
    Set rs = Nothing
    If g3Ready Then
        g3.Close
        Set g3 = Nothing
    End If
    CloseConn
    Set conn = Nothing
    Response.Redirect "login.asp"
    Response.End
End If
If newName = "" Then newName = rs("username") & ""
userName = rs("username") & ""
userClass = rs("urole") & ""
sqQCur = rs("sec_q") & ""
sqSet = (Trim(rs("sec_q") & "") <> "" And Trim(rs("sec_a") & "") <> "")
rs.Close
Set rs = Nothing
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
<% pageTitle = "个人信息" %>
<!--#include file="pagehead.asp"-->
</head>
<body class="has-navbar-fixed-top">
<!--#include file="nav.asp"-->
<section class="section pt-3">
  <div class="container is-max-desktop">
    <h1 class="title is-4">个人信息</h1>
    <%If msg <> "" Then%>
    <div class="notification <%=msgCls%> is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>
    <%If Not sqSet Then%>
    <div class="notification is-info is-light py-2">
      尚未设置密保问题：设置后忘记密码时可在登录页<b>自助找回</b>，无需麻烦管理员。建议在下方「密保设置」中完善。
    </div>
    <%End If%>
    <form method="post" action="myinfo.asp?doing=save" class="box box-narrow" onsubmit="showPageLoading('正在保存…');">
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

    <form method="post" action="myinfo.asp?doing=sq" class="box box-narrow" onsubmit="showPageLoading('正在保存…');">
      <h2 class="title is-5 mb-1">密保设置</h2>
      <p class="help mb-2">用于登录页「忘记密码」的自助找回验证。当前状态：
        <%If sqSet Then%><span class="tag is-success is-light">已设置<%If sqQCur <> "" Then%>（<%=Server.HTMLEncode(sqQCur)%>）<%End If%></span>　如需变更，重新选择问题并填写答案即可<%Else%><span class="tag is-warning is-light">未设置</span><%End If%>
      </p>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="sq_pass">当前密码</label></div>
        <div class="ufield-body"><input class="input" type="password" id="sq_pass" name="sq_pass" autocomplete="current-password" placeholder="修改密保需先验证当前密码"></div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="sq_q">密保问题</label></div>
        <div class="ufield-body">
          <div class="select" style="width:100%;">
            <select id="sq_q" name="sq_q" style="width:100%;" data-custom-target="sq_q_custom">
              <option value="">请选择密保问题…</option>
<%
sqPresets = Array("您就读的小学全称是什么？", "您母亲的名字是什么？", "您出生的城市是哪里？", "您第一辆自行车的品牌是什么？", "您小学班主任的姓名是什么？")
For Each sqP In sqPresets
%>
              <option value="<%=Server.HTMLEncode(sqP)%>"><%=Server.HTMLEncode(sqP)%></option>
<%
Next
%>
              <option value="custom">自定义问题…</option>
            </select>
          </div>
          <input class="input mt-2" type="text" id="sq_q_custom" name="sq_q_custom" maxlength="50" placeholder="自定义问题（2-50 字）" style="display:none;">
        </div>
      </div>
      <div class="ufield">
        <div class="ufield-label"><label class="label" for="sq_a">密保答案</label>
        </div>
        <div class="ufield-body"><input class="input" type="text" id="sq_a" name="sq_a" maxlength="50" placeholder="仅存储加密摘要，任何人不可查看" autocomplete="off"></div>
      </div>
      <div class="ufield-actions">
        <button class="button is-primary is-link" type="submit">
          <span class="icon is-small"><i data-lucide="shield-check"></i></span><span>保存密保问题</span>
        </button>
      </div>
    </form>
  </div>
</section>

<!--#include file="pagefoot.asp"-->

</body>
</html>
