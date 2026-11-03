<!--#include file="siteinfo.asp"-->
<%
' 浏览器门禁：IE 内核无法使用本系统（Bulma/WangEditor 均不支持 IE），
' 统一送往承接引导页 legacy.asp。识别口径与 conn.asp/legacy.asp 一致。
' 本页不含 conn.asp，故按项目惯例内联同款拦截（新增 include 不生效）。
Dim ieGateUA
ieGateUA = Request.ServerVariables("HTTP_USER_AGENT") & ""
If InStr(1, ieGateUA, "MSIE", 1) > 0 Or InStr(1, ieGateUA, "Trident", 1) > 0 Then
    Response.Redirect "legacy.asp"
    Response.End
End If
%>
<% Dim expTip, errTip
expTip = (Request.QueryString("exp") & "" = "1")
Select Case Request.QueryString("err") & ""
    Case "1" errTip = "用户名或密码错误，请重试。"
    Case "2" errTip = "用户名未填写，请输入用户名后登录。"
    Case "3" errTip = "密码未填写，请输入密码后登录。"
    Case Else errTip = ""
End Select %>
<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<% pageTitle = "登录 - " & SITE_NAME %>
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
        <div class="column is-5-tablet is-4-desktop">
          <form method="post" action="loginsave.asp" class="box" onsubmit="showPageLoading('正在验证登录信息…');">
            <h1 class="title is-4 has-text-centered has-text-grey-darker">用户登录</h1>
            <%If expTip Then%>
            <div class="notification is-warning is-light py-2 is-size-7">登录状态已过期或尚未登录，请重新登录。</div>
            <%End If%>
            <%If errTip <> "" Then%>
            <div class="notification is-danger is-light py-2 is-size-7"><%=Server.HTMLEncode(errTip)%><button type="button" class="delete" aria-label="关闭"></button></div>
            <%End If%>
            <div class="field">
              <label class="label is-small" for="login-name">用户名</label>
              <div class="control"><input class="input is-small" type="text" id="login-name" name="name" maxlength="20" placeholder="请输入用户名" autocomplete="username" required></div>
            </div>
            <div class="field">
              <label class="label is-small" for="login-pass">密码</label>
              <div class="control"><input class="input is-small" type="password" id="login-pass" name="pass" maxlength="32" placeholder="请输入密码" autocomplete="current-password" required></div>
            </div>
            <button class="button is-link is-fullwidth" type="submit">
              <span class="icon is-small"><i data-lucide="log-in"></i></span><span>登 录</span>
            </button>
            <p class="help has-text-centered mb-0 mt-2">
              <a href="findpass.asp">忘记密码？</a>　·　<a href="register.asp">记者注册</a>
            </p>
          </form>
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
