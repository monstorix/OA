<% @language="vbscript" %>
<!--#include file="conn.asp" -->
<!--#include file="./g3conn.asp"-->
<!--#include file="md5.inc" -->
<%
' findpass.asp — 密码自助找回（密保问题问答，公内网页面，无需登录）
' 流程（两步，状态存服务端 Session，表单不可篡改目标账号）：
'   第一步：输入用户名 → 校验存在且已设置密保（问题+答案均非空）；
'   第二步：回答密保问题 + 设置新密码 → 答案比对通过即重置。
' 安全口径：
'   1. 答案比对：UCase(MD5(NormAnswer(输入))) 与存储值恒比（NormAnswer 归一化：
'      转小写 + 去全部半/全角空格，与 register/myinfo 设置端一致）；
'   2. 会话级防爆破：连续答错 5 次强制回到第一步；
'   3. 未设置密保的用户统一提示「不存在或未设置」，引导联系管理员；
'   4. 新密码 6-32 位，存储 UCase(MD5(Trim(密码)))，与登录端一致；
'      答案正确但新密码不合规时不消耗尝试次数。
If connReady = False Then
    Response.Redirect "install.asp"
    Response.End
End If

Dim name, ans, np1, np2, step
Dim msg, msgCls, done, fpId, fpName, fpTries, sqQText
Dim rs, sqPresets, sqP

msg = ""
msgCls = "is-danger"
done = False
sqQText = ""

Function NormAnswer(ByVal s)
    Dim t
    t = LCase(Trim(s & ""))
    t = Replace(t, " ", "")
    t = Replace(t, "　", "")
    NormAnswer = t
End Function

Function SqlStr(ByVal s)
    Dim t
    t = s & ""
    t = Replace(t, "\", "\\")
    t = Replace(t, "'", "''")
    t = Replace(t, Chr(0), "")
    SqlStr = "'" & t & "'"
End Function

' 【G3DB 迁移】字面 SQL 只读查询统一经 Q()：G3DB 优先，失败回退 ADODB
' （SQL 文本两路完全一致；名称值经 SqlStr 转义、id 经 CLng 守卫）
Function Q(ByVal sql)
    Dim r
    Set r = Nothing
    If g3Ready Then Set r = g3.Query(sql)
    If Not g3Ready Or IsEmpty(r) Then Set r = conn.Execute(sql)
    Set Q = r
End Function

' 会话状态（服务端权威，第二步绝不接受表单传入的账号标识）
fpId = Session("fp_id") & ""
If fpId = "" Or Not IsNumeric(fpId) Then fpId = "0"
fpId = CLng(fpId)
If fpId < 0 Then fpId = 0
fpName = Session("fp_name") & ""
fpTries = Session("fp_tries") & ""
If fpTries = "" Or Not IsNumeric(fpTries) Then fpTries = "0"

step = Request.Form("step") & ""

If step = "1" Then
    name = Trim(Request.Form("name") & "")
    If name = "" Then
        msg = "请输入用户名"
    Else
        Set rs = Q("SELECT id, username, sec_q, sec_a FROM oauser WHERE username=" & SqlStr(name))
        If rs.EOF Or Trim(rs("sec_q") & "") = "" Or Trim(rs("sec_a") & "") = "" Then
            ' 统一口径不区分「不存在」与「未设置」，降低账号枚举面
            msg = "该用户名不存在，或尚未设置密保问题（未设置时请联系管理员重置密码）"
        Else
            Session("fp_id") = CLng(rs("id"))
            Session("fp_name") = rs("username") & ""
            Session("fp_tries") = 0
            fpId = CLng(rs("id"))
            fpName = rs("username") & ""
            fpTries = "0"
        End If
        rs.Close
        Set rs = Nothing
    End If
ElseIf step = "2" Then
    If fpId = 0 Then
        msg = "会话已失效，请重新从第一步开始"
    Else
        ans = Request.Form("ans") & ""
        np1 = Request.Form("np1") & ""
        np2 = Request.Form("np2") & ""
        Set rs = Q("SELECT username, sec_q, sec_a FROM oauser WHERE id=" & fpId)
        If rs.EOF Or Trim(rs("sec_q") & "") = "" Or Trim(rs("sec_a") & "") = "" Then
            Session.Contents.Remove "fp_id"
            Session.Contents.Remove "fp_name"
            Session.Contents.Remove "fp_tries"
            fpId = 0
            msg = "账号密保状态已变化，请重新从第一步开始"
        ElseIf UCase(md5(NormAnswer(ans))) <> UCase(rs("sec_a") & "") Then
            fpTries = CStr(CLng(fpTries) + 1)
            If CLng(fpTries) >= 5 Then
                Session.Contents.Remove "fp_id"
                Session.Contents.Remove "fp_name"
                Session.Contents.Remove "fp_tries"
                fpId = 0
                msg = "密保答案连续错误 5 次，已返回第一步；可直接重试或联系管理员"
            Else
                Session("fp_tries") = CLng(fpTries)
                msg = "密保答案不正确（还可尝试 " & (5 - CLng(fpTries)) & " 次）"
            End If
        ElseIf Len(Trim(np1)) < 6 Or Len(Trim(np1)) > 32 Then
            msg = "新密码必须为 6-32 位"
        ElseIf np1 <> np2 Then
            msg = "两次输入的新密码不一致"
        Else
            ' 【G3DB 迁移】密码重置参数化，失败回退 ADODB 原拼接
            Dim fpOk, strSqlFp
            fpOk = False
            If g3Ready Then
                g3.Exec "UPDATE oauser SET password=? WHERE id=?", UCase(md5(Trim(np1))), fpId
                If Err.Number = 0 Then
                    fpOk = True
                Else
                    Err.Clear
                End If
            End If
            If fpOk Then
                Session.Contents.Remove "fp_id"
                Session.Contents.Remove "fp_name"
                Session.Contents.Remove "fp_tries"
                fpId = 0
                done = True
                msg = "密码已重置，请使用新密码登录。"
                msgCls = "is-success"
            Else
                strSqlFp = "UPDATE oauser SET password=" & SqlStr(UCase(md5(Trim(np1)))) & " WHERE id=" & fpId
                conn.Execute strSqlFp
                If Err.Number <> 0 Then
                    msg = "密码重置写入失败：" & Err.Description
                    Err.Clear
                Else
                    Session.Contents.Remove "fp_id"
                    Session.Contents.Remove "fp_name"
                    Session.Contents.Remove "fp_tries"
                    fpId = 0
                    done = True
                    msg = "密码已重置，请使用新密码登录。"
                    msgCls = "is-success"
                End If
            End If
        End If
        rs.Close
        Set rs = Nothing
    End If
End If

' 第二步渲染所需的密保问题（自库实时读取，页面渲染前完成）
If fpId > 0 Then
    Set rs = Q("SELECT username, sec_q FROM oauser WHERE id=" & fpId)
    If rs.EOF Then
        Session.Contents.Remove "fp_id"
        Session.Contents.Remove "fp_name"
        Session.Contents.Remove "fp_tries"
        fpId = 0
    Else
        fpName = rs("username") & ""
        sqQText = rs("sec_q") & ""
        If Trim(sqQText) = "" Then
            Session.Contents.Remove "fp_id"
            Session.Contents.Remove "fp_name"
            Session.Contents.Remove "fp_tries"
            fpId = 0
        End If
    End If
    rs.Close
    Set rs = Nothing
End If

If g3Ready Then
    g3.Close
    Set g3 = Nothing
End If
conn.Close
Set conn = Nothing
%>
<!--#include file="siteinfo.asp"-->
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "找回密码 - " & SITE_NAME %>
<!--#include file="pagehead.asp"-->
</head>
<body>
<!--#include file="pageload.asp"-->
<section class="hero is-fullheight is-link is-bold">
  <div class="hero-head">
    <nav class="navbar">
      <div class="container">
        <div class="navbar-brand"><span class="navbar-item has-text-weight-bold"><%=Server.HTMLEncode(SITE_NAME)%></span></div>
      </div>
    </nav>
  </div>
  <div class="hero-body">
    <div class="container">
      <div class="columns is-centered">
        <div class="column is-6-tablet is-5-desktop">
          <div class="box">
            <h1 class="title is-4 has-text-centered has-text-grey-darker">找回密码</h1>
<%
If done Then
%>
            <div class="notification is-success is-light py-2"><%=Server.HTMLEncode(msg)%></div>
            <div class="has-text-centered mt-3">
              <a class="button is-link" href="login.asp">
                <span class="icon is-small"><i data-lucide="log-in"></i></span><span>前往登录</span>
              </a>
            </div>
<%
ElseIf fpId > 0 Then
%>
            <p class="help has-text-centered mb-1">第二步 · 验证密保答案并设置新密码</p>
            <p class="has-text-centered mb-2"><span class="tag is-info is-light"><%=Server.HTMLEncode(fpName)%></span></p>
    <%If msg <> "" Then%>
            <div class="notification <%=msgCls%> is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>
            <form method="post" action="findpass.asp" onsubmit="showPageLoading('正在验证…');">
              <input type="hidden" name="step" value="2">
              <div class="field">
                <label class="label is-small">密保问题</label>
                <div class="control"><input class="input is-small" type="text" value="<%=Server.HTMLEncode(sqQText)%>" readonly></div>
              </div>
              <div class="field">
                <label class="label is-small" for="fp-ans">密保答案</label>
                <div class="control"><input class="input is-small" type="text" id="fp-ans" name="ans" maxlength="50" autocomplete="off" required></div>
              </div>
              <div class="field">
                <label class="label is-small" for="fp-np1">新密码</label>
                <div class="control"><input class="input is-small" type="password" id="fp-np1" name="np1" maxlength="32" placeholder="6-32 位" autocomplete="new-password" required></div>
              </div>
              <div class="field">
                <label class="label is-small" for="fp-np2">确认新密码</label>
                <div class="control"><input class="input is-small" type="password" id="fp-np2" name="np2" maxlength="32" autocomplete="new-password" required></div>
              </div>
              <button class="button is-link is-fullwidth" type="submit">
                <span class="icon is-small"><i data-lucide="key-round"></i></span><span>重置密码</span>
              </button>
            </form>
<%
Else
%>
            <p class="help has-text-centered">输入用户名验证密保问题；尚未设置密保的用户请联系管理员重置。</p>
    <%If msg <> "" Then%>
            <div class="notification <%=msgCls%> is-light py-2"><%=Server.HTMLEncode(msg)%></div>
    <%End If%>
            <form method="post" action="findpass.asp" onsubmit="showPageLoading('正在验证…');">
              <input type="hidden" name="step" value="1">
              <div class="field">
                <label class="label is-small" for="fp-name">用户名</label>
                <div class="control"><input class="input is-small" type="text" id="fp-name" name="name" maxlength="20" value="<%=Server.HTMLEncode(name)%>" autocomplete="username" required></div>
              </div>
              <button class="button is-link is-fullwidth" type="submit">
                <span class="icon is-small"><i data-lucide="shield-question"></i></span><span>下一步：验证密保问题</span>
              </button>
              <p class="help has-text-centered mt-2">想起密码了？<a href="login.asp">直接登录</a></p>
            </form>
<%
End If
%>
          </div>
        </div>
      </div>
    </div>
  </div>
  <div class="hero-foot">
    <div class="content has-text-centered has-text-white-ter pb-3">© 2026 <%=Server.HTMLEncode(SITE_NAME)%></div>
  </div>
</section>
</body>
</html>
